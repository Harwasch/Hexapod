"""Even out painted patches, each spot held to the colour its photos show.

At a cut in the atlas one vertex has a node on each patch. Their colours should meet,
but without the photos to hold them a small patch can drift far from its real colour.
"""

from __future__ import annotations

import json
import time
from array import array
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image

import sfm
from contracts import StageContext

F64 = npt.NDArray[np.float64]
I32 = npt.NDArray[np.int32]
U8 = npt.NDArray[np.uint8]
Bool = npt.NDArray[np.bool_]

#: Hold to the photos and width of the final blend, measured on three scans.
WEIGHT, STRIP_M = 0.03, 0.01
#: Squared weight of a slow change inside a patch (OpenMVS's 0.1) against patches that meet.
SLOW = 0.01
#: Hold on spots fewer than two photos see, and the most these may move, in levels.
LOOSE, LOOSE_MAX = 1e-3, 20.0
#: How far outside its photos a spot may be painted, in levels.
ROOM = 5.0
#: Rounds of averaging with neighbours before comparing paint and photos.
SMOOTH = 5
#: Width at which to compare the photos, and TextureMesh's empty grey (model_scan.EMPTY_COLOR).
WIDE, EMPTY = 960, 128


class _PaintError(ValueError):
    """A reason safe to put in the stage log."""


@dataclass
class Photos:
    """Colours of each vertex in the photos that see it."""

    middle: F64
    low: F64
    high: F64
    count: I32


def _read_obj(path: Path) -> tuple[F64, I32, F64, I32, list[Path]]:
    """TextureMesh triangles and their corners on the pages, in material order."""
    import mesh_lods

    _, pages = mesh_lods._materials(path)
    names = list(pages)
    if not names or len(set(pages.values())) != len(names):
        raise _PaintError("missing or duplicate texture pages")
    if any(p.resolve().parent != path.parent.resolve() for p in pages.values()):
        raise _PaintError("non-local texture pages")
    # Three million corners: keep the numbers packed while reading them.
    vertices, uv = array("d"), array("d")
    faces, indices, material = array("i"), array("i"), array("i")
    active = 0
    with path.open() as stream:
        for line in stream:
            if line.startswith("v "):
                vertices.extend(map(float, line.split()[1:4]))
            elif line.startswith("vt "):
                uv.extend(map(float, line.split()[1:3]))
            elif line.startswith("usemtl "):
                active = names.index(line.split(maxsplit=1)[1].strip())
            elif line.startswith("f "):
                corners = line.split()[1:]
                if len(corners) != 3:
                    raise _PaintError("triangles required")
                for corner in corners:
                    point, texel, *_ = corner.split("/")
                    faces.append(int(point) - 1)
                    indices.append(int(texel) - 1)
                material.append(active)
    v = np.asarray(vertices).reshape(-1, 3)
    f = np.asarray(faces).reshape(-1, 3)
    tex = np.asarray(indices).reshape(-1, 3)
    if not len(f) or f.min() < 0 or f.max() >= len(v) or tex.min() < 0:
        raise _PaintError("invalid textured OBJ")
    return v, f, np.asarray(uv).reshape(-1, 2)[tex], np.asarray(material), list(pages.values())


def joined(f: I32, uv: F64, ids: I32) -> tuple[I32, I32]:
    """(patch of each face, patch-vertex node of each corner) of a painted surface."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n = len(f)
    ends = np.concatenate([np.stack([f[:, i], f[:, (i + 1) % 3]], 1) for i in range(3)])
    tex = np.concatenate([np.stack([uv[:, i], uv[:, (i + 1) % 3]], 1) for i in range(3)])
    own = np.tile(np.arange(n, dtype=np.int32), 3)
    flip = ends[:, 0] > ends[:, 1]
    ends[flip], tex[flip] = ends[flip, ::-1], tex[flip, ::-1]
    order = np.lexsort((ends[:, 1], ends[:, 0]))
    ends, tex, own = ends[order], tex[order], own[order]
    same = (ends[1:] == ends[:-1]).all(1) & (ids[own[1:]] == ids[own[:-1]])
    same &= abs(tex[1:] - tex[:-1]).max((1, 2)) < 1e-5
    a, b = own[1:][same], own[:-1][same]
    _, patch = connected_components(coo_matrix((np.ones(len(a)), (a, b)), (n, n)), False)
    key = f.astype(np.int64) * (int(patch.max()) + 1) + patch[:, None]
    _, node = np.unique(key.ravel(), return_inverse=True)
    return patch, node.reshape(n, 3).astype(np.int32)


def solve(
    c: F64,
    target: F64,
    seen: Bool,
    inner: I32,
    meets: I32,
    weight: float,
) -> F64:
    """The correction per node: patches meet, it changes slowly, it stays near `target`."""
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.linalg import cg

    n = len(c)
    hold = np.where(seen, weight, LOOSE)
    rows = np.concatenate([inner, meets])
    w = np.concatenate([np.full(len(inner), SLOW), np.ones(len(meets))])
    a, b = rows.T
    links = coo_matrix((w, (a, b)), (n, n))
    links = (links + links.T).tocsr()
    total = np.asarray(links.sum(1)).ravel() + hold
    left = diags(total) - links
    x = np.zeros_like(c)
    for k in range(3):
        right = hold * np.where(seen, target[:, k], 0)
        gap = c[meets[:, 1], k] - c[meets[:, 0], k]
        np.add.at(right, meets[:, 0], gap)
        np.add.at(right, meets[:, 1], -gap)
        x[:, k], failed = cg(left, right, rtol=1e-5, maxiter=3000, M=diags(1 / total))
        if failed:
            raise _PaintError("paint correction did not settle")
    return x


def bounded(c: F64, x: F64, low: F64, high: F64, seen: Bool) -> F64:
    held = np.clip(c + x, low - ROOM, high + ROOM) - c
    return np.where(seen[:, None], held, np.clip(x, -LOOSE_MAX, LOOSE_MAX))


def strips(
    c: F64,
    use: Bool,
    inner: I32,
    meets: I32,
    vertex: I32,
    v: F64,
    width: float,
) -> F64:
    """Close the gaps left between patches, in a strip `width` wide on either side of a border.

    At the border both patches go to the colour between them; that fades to nothing over the
    strip, so the middle of a patch keeps its paint. `c`: paint per node after the evening.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra

    n = len(c)
    if not len(meets):
        return np.zeros_like(c)
    total = np.zeros((len(v), 3))
    border = np.zeros(n, bool)
    border[meets] = True
    border &= use
    np.add.at(total, vertex[border], c[border])
    count = np.bincount(vertex[border], minlength=len(v))
    ends = np.flatnonzero(border)
    gap = total[vertex[ends]] / count[vertex[ends], None] - c[ends]
    a, b = inner.T
    long = np.linalg.norm(v[vertex[a]] - v[vertex[b]], axis=1) + 1e-9
    graph = coo_matrix((long, (a, b)), (n, n)).tocsr()
    far, _, source = dijkstra(
        graph, False, ends, limit=width, min_only=True, return_predecessors=True
    )
    at = np.full(n, -1)
    at[ends] = np.arange(len(ends))
    out = np.zeros_like(c)
    hit = np.flatnonzero(np.isfinite(far) & use)
    out[hit] = gap[at[source[hit]]] * (1 - far[hit] / width)[:, None]
    return out


def links(f: I32, node: I32) -> tuple[I32, I32]:
    """Node pairs inside a patch, and pairs at one vertex in different patches."""
    inner = np.concatenate([node[:, [i, (i + 1) % 3]] for i in range(3)])
    # Sort one integer per edge. Node numbers already run in vertex, patch order.
    inner.sort(axis=1)
    n = int(node.max()) + 1
    keys = np.unique(inner[:, 0].astype(np.int64) * n + inner[:, 1])
    inner = np.stack(divmod(keys, n), 1).astype(np.int32)
    vertex = np.empty(n, np.int32)
    vertex[node.ravel()] = f.ravel()
    meets = []
    for step in range(1, 12):
        same = vertex[step:] == vertex[:-step]
        if not same.any():
            break
        a = np.flatnonzero(same).astype(np.int32)
        meets.append(np.stack([a, a + step], 1))
    return inner, np.concatenate(meets) if meets else np.zeros((0, 2), np.int32)


def smooth(values: F64, use: Bool, inner: I32) -> F64:
    """Averages with the neighbours in the patch that are in `use`."""
    a, b = np.concatenate([inner, inner[:, ::-1]]).T
    keep = use[a] & use[b]
    a, b, n = a[keep], b[keep], len(values)
    count = np.bincount(a, minlength=n) + 1.0
    out = values.astype(float)
    for _ in range(SMOOTH):
        out = np.stack([(np.bincount(a, out[b, k], n) + out[:, k]) / count for k in range(3)], 1)
    return out


def _scene(vertices: F64, faces: I32) -> Any:
    import open3d as o

    # Each photo or page already has its own worker.
    scene = o.t.geometry.RaycastingScene(nthreads=1)
    scene.add_triangles(
        o.core.Tensor(vertices.astype(np.float32)), o.core.Tensor(faces.astype(np.uint32))
    )
    return scene


def _sample(
    path: Path, camera: sfm.Camera, image: sfm.Image, v: F64, normal: F64, mesh: Any
) -> tuple[I32, U8]:
    """Cast only the pixel-centre rays at projected vertices. Their hit distance is optical z."""
    import cv2
    import open3d as o

    if camera.model == "PINHOLE":
        fx, fy, cx, cy = camera.params
    elif camera.model == "SIMPLE_PINHOLE":
        fx, cx, cy = camera.params
        fy = fx
    else:
        raise _PaintError("expected undistorted cameras")
    w, h = WIDE, round(camera.height * WIDE / camera.width)
    k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])
    k[:2] *= w / camera.width
    centre, rotation = image.centre, image.rotation
    q = (v - centre) @ rotation.T
    uv = (q @ k.T)[:, :2] / np.maximum(q[:, 2:], 1e-9)
    ok = (q[:, 2] > 0) & (uv >= 4).all(1) & (uv < [w - 4, h - 4]).all(1)
    i = np.flatnonzero(ok)
    look = v[i] - centre
    facing = abs((look * normal[i]).sum(1)) / np.linalg.norm(look, axis=1)
    i = i[facing > 0.3]
    if not len(i):
        return i.astype(np.int32), np.empty((0, 3), np.uint8)

    x, y = np.floor(uv[i]).astype(int).T
    rays = np.empty((len(i), 6), np.float32)
    rays[:, :3] = centre
    rays[:, 3:] = np.c_[x + 0.5, y + 0.5, np.ones(len(i))] @ np.linalg.inv(k).T @ rotation
    depth = mesh.cast_rays(o.core.Tensor(rays), nthreads=1)["t_hit"].numpy()
    z = q[i, 2]
    # Allow for the nearest pixel, but reject a surface behind the first one.
    visible = abs(depth - z) <= 0.01 + 0.005 * z

    photo = cv2.imread(str(path), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if photo is None or photo.shape[:2] != (camera.height, camera.width):
        raise _PaintError("missing or mismatched undistorted photo")
    real = cv2.resize(photo, (w, h), interpolation=cv2.INTER_AREA)
    real = cv2.GaussianBlur(real, (0, 0), 1.5)
    return i[visible].astype(np.int32), real[y[visible], x[visible], ::-1]


def _colours(samples: list[tuple[I32, U8]], n: int) -> Photos:
    """Rank one channel at a time, keeping the samples as bytes even for the median."""
    middle, low, high = (np.zeros((n, 3)) for _ in range(3))
    count = np.zeros(n, np.int32)
    # Each photo's vertices are in order. Bound the scratch space even with 350 views.
    for first in range(0, n, 32768):
        stop = min(n, first + 32768)
        parts = [slice(*np.searchsorted(i, [first, stop])) for i, _ in samples]
        who = np.concatenate([i[p] for (i, _), p in zip(samples, parts, strict=True)]) - first
        what = np.concatenate([c[p] for (_, c), p in zip(samples, parts, strict=True)])
        counts = np.bincount(who, minlength=stop - first)
        count[first:stop] = counts
        some = np.flatnonzero(counts)
        c = counts[some]
        start = np.cumsum(c) - c
        for k in range(3):
            # Sort by vertex then level. Only the low byte of each key is the colour.
            ranked = np.sort((who << 8) | what[:, k]) & 255
            middle[first + some, k] = (ranked[start + (c - 1) // 2] + ranked[start + c // 2]) / 2
            low[first + some, k], high[first + some, k] = ranked[start], ranked[start + c - 1]
    return Photos(middle, low, high, count)


def shown(work: Path, v: F64, f: I32, threads: int) -> Photos:
    """Use the undistorter's own photos and cameras, in the atlas frame."""
    import cv2
    import open3d as o

    model = sfm.read_model(work / "sparse")
    if not model.images:
        raise _PaintError("no undistorted photos")
    cameras = {c.id: c for c in model.cameras}
    mesh = _scene(v, f)
    # The first cast builds the index. Finish it before sharing the scene.
    mesh.cast_rays(o.core.Tensor([[0, 0, 0, 0, 0, 1]], dtype=o.core.float32), nthreads=1)
    tri = v[f]
    flat = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal = np.stack(
        [np.bincount(f.ravel(), np.repeat(flat[:, k], 3), len(v)) for k in range(3)], 1
    )
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)

    def one(image: sfm.Image) -> tuple[I32, U8]:
        path = work / "images" / image.name
        return _sample(path, cameras[image.camera_id], image, v, normal, mesh)

    previous = cv2.getNumThreads()
    try:
        cv2.setNumThreads(1)
        with ThreadPoolExecutor(threads) as pool:
            samples = list(pool.map(one, model.images))
    finally:
        cv2.setNumThreads(previous)
    return _colours(samples, len(v))


def outside(c: F64, seen: Bool, vertex: I32, photos: Photos) -> float:
    """Share of nodes two photos see that are beyond every photo by more than twice ROOM."""
    if not seen.any():
        return 0.0
    over = np.maximum(photos.low[vertex] - c, c - photos.high[vertex]).max(1)
    return float((over[seen] > 2 * ROOM).mean())


def painted(page: U8, uv: F64, node: I32) -> tuple[F64, Bool]:
    """Mean paint around each node of one page, and whether it is painted at all."""
    import cv2

    n = int(node.max()) + 1
    total, count = np.zeros((n, 3)), np.zeros(n)
    blank = np.ones(n, bool)
    for main in (0.9, 0.7, 0.5):
        for corner in range(3):
            share = np.full(3, (1 - main) / 2)
            share[corner] = main
            at = (uv * share[None, :, None]).sum(1)
            xy = (at * [1, -1] + [0, 1]) * page.shape[1::-1] - 0.5
            got = np.empty((len(uv), 3), np.float32)
            # remap requires both dimensions below 32767.
            for first in range(0, len(uv), 30000):
                part = slice(first, first + 30000)
                values = cv2.remap(
                    page,
                    xy[part, None].astype(np.float32),
                    None,
                    cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_REPLICATE,
                )
                got[part] = values[:, 0]
            where = node[:, corner]
            for k in range(3):
                total[:, k] += np.bincount(where, got[:, k], n)
            count += np.bincount(where, minlength=n)
            blank[where[abs(got - EMPTY).max(1) > 3]] = False
    return total / count[:, None], ~blank


def _apply(page: U8, change: npt.NDArray[np.float32]) -> None:
    """Leave TextureMesh's empty spot and grey padding alone, even beside painted texels."""
    import cv2

    grey = (EMPTY, EMPTY, EMPTY)
    change[cv2.inRange(page, grey, grey) != 0] = 0
    page[:] = np.rint(np.clip(page + change, 0, 255)).astype(np.uint8)


def spread(page: U8, faces: F64, x: F64) -> None:
    """Interpolate the corrections at the three corners over the texels of each triangle."""
    import cv2
    import open3d as o

    h, w = page.shape[:2]
    flat = np.column_stack([faces.reshape(-1, 2), np.zeros(3 * len(faces))])
    plane = _scene(flat, np.arange(len(flat), dtype=np.int32).reshape(-1, 3))
    # Limit live rays per worker. Four extra rows each way give the 9x9 blur its neighbours.
    step = max(1, 262144 // w)
    for top in range(0, h, step):
        bottom = min(top + step, h)
        first = max(0, top - 4)
        rows = np.arange(first, min(bottom + 4, h))
        ray = np.zeros((len(rows), w, 6), np.float32)
        ray[..., 0], ray[..., 1] = np.arange(w) + 0.5, rows[:, None] + 0.5
        ray[..., 2], ray[..., 5] = 1, -1
        hit = plane.cast_rays(o.core.Tensor(ray), nthreads=1)
        mask = np.isfinite(hit["t_hit"].numpy())
        b = hit["primitive_uvs"].numpy()[mask]
        corner = x[hit["primitive_ids"].numpy()[mask]]
        out = np.zeros((*mask.shape, 3), np.float32)
        out[mask] = (corner * np.c_[1 - b.sum(1), b][..., None]).sum(1)
        near = np.maximum(cv2.blur(mask.astype(np.float32), (9, 9)), 1e-6)[..., None]
        border = cv2.blur(out, (9, 9)) / near * (near > 1e-3)
        change = np.where(mask[..., None], out, border)
        _apply(page[top:bottom], change[top - first : bottom - first])


def _pages(
    paths: list[Path],
    uv: F64,
    ids: I32,
    node: I32,
    threads: int,
    changes: F64 | None = None,
    target: Path | None = None,
) -> tuple[F64, Bool]:
    """Sample the original pages, or even them in staging and sample the result."""
    n = int(node.max()) + 1
    c, use = np.zeros((n, 3)), np.zeros(n, bool)

    def one(i: int) -> None:
        path = paths[i]
        own = ids == i
        coords = uv[own]
        # Every node belongs to just one page. Workers write disjoint rows.
        vertices, local = np.unique(node[own].ravel(), return_inverse=True)
        with Image.open(path) as image:
            kind = image.format
            page = np.array(image if image.mode == "RGB" else image.convert("RGB"))
        if changes is not None and target is not None:
            xy = (coords * [1, -1] + [0, 1]) * page.shape[1::-1]
            spread(page, xy, changes[node[own]])
            # TextureMesh writes JPEG unless told otherwise, and the packing step encodes the
            # page once more: nearly lossless here, so the two do not add up.
            Image.fromarray(page).save(
                target / path.name, format=kind, quality=100, subsampling=0, compress_level=1
            )
        c[vertices], use[vertices] = painted(page, coords, local.reshape(-1, 3).astype(np.int32))

    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(one, range(len(paths))))
    return c, use


def _correct(
    c: F64,
    use: Bool,
    photos: Photos,
    vertex: I32,
    seen: Bool,
    inner: I32,
    meets: I32,
) -> F64:
    near = smooth(c, use, inner)
    middle, low, high = (
        smooth(np.where(seen[:, None], values[vertex], 0), seen, inner)
        for values in (photos.middle, photos.low, photos.high)
    )
    # Compare over the same neighbours, or a spot beside an unseen one is pulled off.
    target = middle - smooth(np.where(seen[:, None], c, 0), seen, inner)
    x = solve(near, target, seen, inner, meets, WEIGHT)
    x = bounded(near, x, low, high, seen)
    x[~use] = 0
    return x


def _packages() -> None:
    """Import what the steps after the painting need, so that a missing one costs nothing."""
    import cv2  # noqa: F401
    import open3d  # type: ignore[import-not-found,unused-ignore]  # noqa: F401
    import scipy.sparse.csgraph
    import scipy.sparse.linalg  # noqa: F401


def paint(
    ctx: StageContext,
    command: list[str],
    texture: Callable[[StageContext, list[str]], None],
    measured: float | None,
) -> bool:
    """True when the fine atlas is ready. On failure let the caller paint the usual way."""
    work = ctx.work_dir
    seconds: dict[str, float] = {}
    phase = "packages"
    start = time.monotonic()

    def next_part(name: str) -> None:
        nonlocal phase, start
        now = time.monotonic()
        seconds[phase] = round(now - start, 2)
        phase, start = name, now

    try:
        _packages()
        next_part("texture")
        texture(ctx, [*command, "--global-seam-leveling", "0", "--local-seam-leveling", "0"])
        next_part("read")
        threads = int(ctx.param("threads", 4))
        v, f, uv, ids, paths = _read_obj(work / "atlas.obj")
        next_part("shown")
        photos = shown(work, v, f, threads)
        next_part("patches")
        _, node = joined(f, uv, ids)
        vertex = np.empty(int(node.max()) + 1, np.int32)
        vertex[node.ravel()] = f.ravel()
        inner, meets = links(f, node)
        next_part("painted")
        c, use = _pages(paths, uv, ids, node, threads)
        seen = use & (photos.count[vertex] >= 2)
        next_part("solve")
        inner = inner[use[inner].all(1)]
        meets = meets[use[meets].all(1)]
        x = _correct(c, use, photos, vertex, seen, inner, meets)
        next_part("strips")
        # mesh_lods scales the OBJ to metres only afterwards. measured is units per metre.
        width = STRIP_M * (1.0 if measured is None else measured)
        x += strips(c + x, use, inner, meets, vertex, v, width)
        next_part("pages")
        with TemporaryDirectory(dir=work) as temporary:
            staging = Path(temporary)
            after, _ = _pages(paths, uv, ids, node, threads, x, staging)
            for path in paths:
                (staging / path.name).replace(path)
        next_part("report")
        report = {
            "nodes": len(vertex),
            "seen": float(seen.sum() / max(1, int(use.sum()))),
            "outside_before": outside(c, seen, vertex, photos),
            "outside_after": outside(after, seen, vertex, photos),
            "seconds": seconds,
        }
        ctx.log(f"even paint: {json.dumps(report)}")
        return True
    except Exception as error:
        # The ordinary run can produce fewer pages. Leave none of the first run behind.
        for path in work.glob("atlas*"):
            if path.is_file():
                path.unlink(missing_ok=True)
        # Library errors may include private paths or the contents of a command.
        reason = type(error).__name__
        if isinstance(error, OSError) and error.errno is not None:
            reason += f" (errno {error.errno})"
        elif isinstance(error, _PaintError):
            reason = str(error)
        ctx.log(f"even paint: {phase} failed ({reason}), painting the usual way")
        return False
