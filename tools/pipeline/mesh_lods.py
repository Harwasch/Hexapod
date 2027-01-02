"""The automatic scan mesh: OpenMVS's textured mesh as web GLB levels of detail.

`photo-mesh` (recipes/photo-mesh.yaml) reuses `model_scan.openmvs` for the dense cloud,
surface, refinement and texture, then publishes levels the web can draw at once:

- lod 0: the refined surface decimated by TextureMesh to about `coarse_triangles`,
  textured again into one atlas no larger than `coarse_texture` px (pages merged here
  when OpenMVS needs more than one), so a place opens on one small download;
- lod 1: the full textured mesh, simplified by gltfpack to at most `fine_triangles`
  (counted after packing, packed again when gltfpack stops short, refused if it never fits);
- a focus build (Make it better, Focus area) writes one finer level, `focus_lod`, cropped
  to the focus sphere, instead of the two above. Only the area around it is built
  (`focus_region.py`).

Every level is held to its ceiling the same way: lod 0 to `coarse_triangles`, lod 1 and a
focus level to `fine_triangles`.

With `detail_blocks: true` (off in every recipe) the finest level is also cut into blocks a
viewer loads bit by bit, one file named under `blocks` in `real.json`.

Surfaces no photo saw are coloured from the surfaces around them (`paint_gaps`).

GLBs are plain glTF 2.0 (gltfpack without `-c`/`-tc`: KHR_mesh_quantization only) with
embedded JPEG textures, in the capture's ARKit frame (metres, Y-up). `real.json` lists
them; the API worker (apps/api/app/worker/mesh_publish.py) turns it into scene elements.
"""

from __future__ import annotations

import dataclasses
import json
import math
import struct
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

import arkit_ingest
import block_pack
import detail_blocks
import fill_depth
import focus_region
import lidar_surface
import live_payload
import model_scan
import paint_gaps
import sfm
import surface_areas
import true_scale
from contracts import StageContext, StageOutcome
from errors import QualityGateError

SCHEMA = "mesh-lods/1"
DOCUMENT = "real.json"
COARSE_TRIANGLES = 50_000
COARSE_TEXTURE = 2048
FINE_TRIANGLES = 1_000_000
#: gltfpack runs per level before an output still over its triangle ceiling is refused.
PACK_TRIES = 3
JPEG_QUALITY = 88


def ply_faces(path: Path) -> int:
    """The face count in a PLY header (OpenMVS writes binary PLY with an ASCII header)."""
    with path.open("rb") as handle:
        for _ in range(64):
            line = handle.readline().decode("ascii", "replace").strip()
            if line.startswith("element face "):
                return int(line.split()[2])
            if line == "end_header":
                break
    raise ValueError(f"{path.name} has no face element")


def obj_faces(obj: Path) -> int:
    with obj.open() as handle:
        return sum(1 for line in handle if line.startswith("f "))


def _materials(obj: Path) -> tuple[Path | None, dict[str, Path]]:
    """The OBJ's MTL file and each material's diffuse texture."""
    mtl = None
    with obj.open() as handle:
        for line in handle:
            if line.startswith("mtllib "):
                mtl = obj.parent / line.split(maxsplit=1)[1].strip()
                break
            if line.startswith(("v ", "f ")):
                break
    textures: dict[str, Path] = {}
    if mtl is None or not mtl.is_file():
        return mtl, textures
    current = None
    for line in mtl.read_text().splitlines():
        parts = line.strip().split(maxsplit=1)
        if len(parts) == 2 and parts[0] == "newmtl":
            current = parts[1]
        elif len(parts) == 2 and parts[0] == "map_Kd" and current is not None:
            textures[current] = mtl.parent / parts[1]
    return mtl, textures


def _jpeg(source: Path, target: Path, limit: int | None) -> None:
    with Image.open(source) as image:
        page = image.convert("RGB")
        if limit is not None and max(page.size) > limit:
            scale = limit / max(page.size)
            page = page.resize(
                (max(1, round(page.width * scale)), max(1, round(page.height * scale))),
                Image.Resampling.LANCZOS,
            )
        page.save(target, "JPEG", quality=JPEG_QUALITY)


def jpeg_textures(obj: Path, target: Path, limit: int | None) -> int:
    """`target`: `obj` with JPEG textures of at most `limit` px a side. Returns pages."""
    _, textures = _materials(obj)
    lines = [f"mtllib {target.stem}.mtl\n"]
    with obj.open() as handle:
        lines += [line for line in handle if not line.startswith("mtllib ")]
    target.write_text("".join(lines))
    material_lines = []
    for index, (name, texture) in enumerate(textures.items()):
        page = f"{target.stem}_{index}.jpg"
        _jpeg(texture, target.parent / page, limit)
        material_lines += [f"newmtl {name}", "Kd 1 1 1", f"map_Kd {page}", ""]
    (target.parent / f"{target.stem}.mtl").write_text("\n".join(material_lines))
    return len(textures)


def single_atlas(obj: Path, target: Path, limit: int) -> None:
    """`target`: `obj` with all its texture pages packed into one JPEG atlas of `limit` px.

    Pages go on a g x g grid (g = ceil(sqrt(pages))), each squeezed to limit/g px; every
    face corner gets its own texture coordinate, remapped into its page's cell.
    """
    _, textures = _materials(obj)
    names = list(textures)
    if not names:
        raise ValueError(f"{obj.name} has no textured material")
    grid = math.ceil(math.sqrt(len(names)))
    cell = limit // grid
    atlas = Image.new("RGB", (cell * grid, cell * grid))
    for index, name in enumerate(names):
        with Image.open(textures[name]) as page:
            tile = page.convert("RGB").resize((cell, cell), Image.Resampling.LANCZOS)
        atlas.paste(tile, ((index % grid) * cell, (index // grid) * cell))
    atlas.save(target.parent / f"{target.stem}_0.jpg", "JPEG", quality=JPEG_QUALITY)
    (target.parent / f"{target.stem}.mtl").write_text(
        f"newmtl atlas\nKd 1 1 1\nmap_Kd {target.stem}_0.jpg\n"
    )
    uvs: list[tuple[float, float]] = []
    material = 0
    out = [f"mtllib {target.stem}.mtl\n", "usemtl atlas\n"]
    faces: list[str] = []
    corners = 0
    with obj.open() as handle:
        for line in handle:
            if line.startswith("vt "):
                text_u, text_v = line.split()[1:3]
                uvs.append((float(text_u), float(text_v)))
            elif line.startswith("v "):
                out.append(line)
            elif line.startswith("usemtl "):
                name = line.split(maxsplit=1)[1].strip()
                material = names.index(name) if name in names else 0
            elif line.startswith("f "):
                column, row = material % grid, material // grid
                refs = []
                for corner in line.split()[1:]:
                    parts = corner.split("/")
                    u, v = uvs[int(parts[1]) - 1] if len(parts) > 1 and parts[1] else (0.0, 0.0)
                    u = min(max(u, 0.0), 1.0)
                    v = min(max(v, 0.0), 1.0)
                    corners += 1
                    out.append(f"vt {(column + u) / grid:.6f} {(grid - row - 1 + v) / grid:.6f}\n")
                    refs.append(f"{parts[0]}/{corners}")
                faces.append("f " + " ".join(refs) + "\n")
    target.write_text("".join(out + faces))


def _vertices(obj: Path) -> np.ndarray:
    rows = []
    with obj.open() as handle:
        for line in handle:
            if line.startswith("v "):
                rows.append(line.split()[1:4])
    return np.asarray(rows, dtype=np.float64).reshape(-1, 3)


def obj_bounds(obj: Path) -> list[float]:
    """min xyz then max xyz of the vertices the faces use."""
    vertices = _vertices(obj)
    used = np.zeros(len(vertices), bool)
    with obj.open() as handle:
        for line in handle:
            if line.startswith("f "):
                for corner in line.split()[1:]:
                    used[int(corner.split("/")[0]) - 1] = True
    if not used.any():
        raise ValueError(f"{obj.name} has no faces")
    kept = vertices[used]
    return [*kept.min(0).tolist(), *kept.max(0).tolist()]


def crop_obj(obj: Path, target: Path, focus: arkit_ingest.Focus) -> int:
    """`target`: the faces of `obj` whose centroid lies inside the focus sphere."""
    vertices = _vertices(obj)
    centre, radius = focus
    kept = 0
    with obj.open() as handle, target.open("w") as out:
        for line in handle:
            if line.startswith("f "):
                ids = [int(c.split("/")[0]) - 1 for c in line.split()[1:]]
                if np.linalg.norm(vertices[ids].mean(0) - centre) > radius:
                    continue
                kept += 1
            out.write(line)
    if kept == 0:
        raise ValueError("the mesh has no surface inside the focus area")
    return kept


def glb_triangles(path: Path) -> int:
    """Triangles in a GLB, from its JSON chunk's index (or position) accessor counts."""
    data = path.read_bytes()
    magic, _, _ = struct.unpack_from("<4sII", data)
    length, kind = struct.unpack_from("<I4s", data, 12)
    if magic != b"glTF" or kind != b"JSON":
        raise ValueError(f"{path.name} is not a GLB")
    document = json.loads(data[20 : 20 + length])
    accessors = document.get("accessors", [])
    total = 0
    for mesh in document.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            if primitive.get("mode", 4) != 4:
                continue
            index = primitive.get("indices", primitive.get("attributes", {}).get("POSITION"))
            if index is not None:
                total += int(accessors[index]["count"]) // 3
    return total


def _pack(ctx: StageContext, source: Path, target: Path, faces: int, ceiling: int | None) -> None:
    """gltfpack `source` into `target` with at most `ceiling` triangles.

    `-si` is a target ratio, not a bound: gltfpack stops early where a simplification
    would break UV seams or borders. So the output is counted, and an output over the
    ceiling is packed again from the source at a ratio scaled by how far it missed (with
    5% to spare), up to `PACK_TRIES` packs; one still over is refused.
    """
    ratio = 1.0 if ceiling is None else min(1.0, ceiling / max(faces, 1))
    for _ in range(PACK_TRIES):
        command = ["gltfpack", "-i", str(source), "-o", str(target)]
        if ratio < 1:
            command += ["-si", f"{ratio:.6f}"]
        ctx.run(command)
        kept = glb_triangles(target)
        if ceiling is None or kept <= ceiling:
            _paint(ctx, target)
            return
        ratio *= 0.95 * ceiling / kept
    target.unlink(missing_ok=True)
    raise ValueError(
        f"{target.name} is {kept} triangles, over its {ceiling} triangle ceiling "
        f"after {PACK_TRIES} packs"
    )


def _paint(ctx: StageContext, target: Path) -> None:
    """Colour what no photo saw. The build is long and paid for, so a file this cannot
    read is published as it is: `EMPTY_COLOR` grey there, not refused."""
    try:
        painted, done = paint_gaps.paint(target.read_bytes())
    except Exception as error:
        ctx.log(f"{target.name}: left the surfaces no photo saw grey: {error!r}")
        return
    target.write_bytes(painted)
    ctx.log(
        f"{target.name}: coloured {done['painted']} triangles no photo saw, "
        f"dropped {done['dropped']} loose ones"
    )


def _true_size(ctx: StageContext) -> dict[str, Any] | None:
    """The mesh's size against the phone's LiDAR, when the recipe asks and there is any."""
    if not bool(ctx.param("true_scale", False)) or not ctx.has_input(fill_depth.LIDAR):
        return None
    with np.load(ctx.input(fill_depth.LIDAR)) as lidar:
        report = true_scale.measure(ctx.input("poses"), dict(lidar))
    if ctx.param("surface", "photos") == "lidar":
        report = true_scale.for_lidar_surface(report)
    ctx.log(true_scale.summary(report))
    return report


#: Pairs of frames below which `surfaces` says too little to refuse a model.
JUDGED_PAIRS = true_scale.JUDGED_PAIRS


def _refuse_bent(ctx: StageContext, size: dict[str, Any] | None) -> None:
    """A scan whose parts were solved apart shows its walls twice: stop before paying for it."""
    least = float(ctx.param("min_surface_fit", 0.0))
    fit = (size or {}).get("surfaces") or {}
    if fit.get("pairs", 0) >= JUDGED_PAIRS and fit["within2cm"] < least:
        raise QualityGateError(
            "surface-fit",
            fit["within2cm"],
            least,
            reason="the same surfaces do not lie on each other; scan again, more slowly",
        )


def _covered(ctx: StageContext, size: dict[str, Any] | None) -> float | None:
    """The share of the phone's LiDAR this surface accounts for: the worker keeps the first
    model when the final one has lost much of the room. It never stops a build."""
    if not ctx.has_input(fill_depth.LIDAR):
        return None
    try:
        with np.load(ctx.input(fill_depth.LIDAR)) as lidar:
            planes = {key: lidar[key] for key in lidar.files}
        surface = surface_areas.read_ply(ctx.work_dir / "high.ply")
        return true_scale.covered(ctx.input("poses"), planes, *surface, size)
    except Exception as error:
        ctx.log(f"the surface could not be held against the LiDAR: {error}")
        return None


def build(ctx: StageContext, target: str = "real") -> StageOutcome:
    if ctx.param("backend", "openmvs") != "openmvs":
        raise ValueError("only OpenMVS is enabled")
    ctx = live_payload.observe(ctx)
    focus = arkit_ingest.focus_of(ctx.param("focus"))
    size = _true_size(ctx)
    _refuse_bent(ctx, size)
    known = size is not None and size["reason"] is None
    source = model_scan.openmvs(
        ctx,
        1 / size["factor"] if size is not None and known else None,
        None if focus is None else focus_region.unscaled(focus, size),
    )
    out = ctx.output(target)
    work = ctx.work_dir
    covered = None if focus is not None else _covered(ctx, size)
    if size is not None and size["factor"] != 1:
        true_scale.scale_obj(source, size["factor"], size["centre"])
    levels: list[dict[str, Any]] = []
    coarse_triangles = int(ctx.param("coarse_triangles", COARSE_TRIANGLES))
    coarse_texture = int(ctx.param("coarse_texture", COARSE_TEXTURE))
    fine_triangles = int(ctx.param("fine_triangles", FINE_TRIANGLES))
    fine_texture = ctx.param("fine_texture")
    fine_limit = None if fine_texture is None else int(fine_texture)
    if focus is not None:
        total = 2
        model_scan._progress(ctx, "export", 0, total)
        kept = crop_obj(source, work / "focus-crop.obj", focus)
        jpeg_textures(work / "focus-crop.obj", work / "focus.obj", fine_limit)
        lod = int(ctx.param("focus_lod", 2))
        model_scan._progress(ctx, "export", 1, total)
        _pack(ctx, work / "focus.obj", out / f"lod{lod}.glb", kept, fine_triangles)
        levels.append(_level(out, lod, work / "focus.obj", fine_limit))
    else:
        faces = ply_faces(work / "high.ply")
        total = 3
        model_scan._progress(ctx, "export", 0, total)
        # TextureMesh decimates before it textures, so the coarse atlas is spent on the
        # coarse faces only: far sharper than shrinking the fine atlas.
        ratio = min(1.0, coarse_triangles / max(faces, 1))
        surface, reduce = "high.ply", ["--decimate", f"{ratio:.6f}"]
        if ctx.param("surface", "photos") == "lidar" and ratio < 1:
            # OpenMVS's own reduction leaves sheets touching at a point here, and it then
            # aborts on them. The grid makes a coarse surface as cleanly as a fine one.
            voxel = float(ctx.param("surface_voxel_m", lidar_surface.VOXEL_M)) / ratio**0.5
            known_scale = 1 / size["factor"] if size is not None and known else 1.0
            lidar_surface.build(
                ctx.input("poses"),
                ctx.input(fill_depth.LIDAR),
                work / "coarse.ply",
                voxel=voxel,
                scale=known_scale,
            )
            surface, reduce = "coarse.ply", []
        model_scan.texture(
            ctx,
            [
                "TextureMesh",
                "dense.mvs",
                "-m",
                surface,
                "-o",
                "coarse.obj",
                "--export-type",
                "obj",
                *reduce,
                "--resolution-level",
                str(int(ctx.param("coarse_resolution_level", 1))),
                "--max-texture-size",
                str(coarse_texture),
                "--empty-color",
                model_scan.EMPTY_COLOR,
                "--max-threads",
                str(int(ctx.param("threads", 4))),
            ],
        )
        if size is not None and size["factor"] != 1:
            true_scale.scale_obj(work / "coarse.obj", size["factor"], size["centre"])
        single_atlas(work / "coarse.obj", work / "lod0.obj", coarse_texture)
        model_scan._progress(ctx, "export", 1, total)
        _pack(
            ctx, work / "lod0.obj", out / "lod0.glb", obj_faces(work / "lod0.obj"), coarse_triangles
        )
        levels.append(_level(out, 0, work / "lod0.obj", coarse_texture))
        if faces > coarse_triangles:
            jpeg_textures(source, work / "lod1.obj", fine_limit)
            model_scan._progress(ctx, "export", 2, total)
            _pack(ctx, work / "lod1.obj", out / "lod1.glb", faces, fine_triangles)
            levels.append(_level(out, 1, work / "lod1.obj", fine_limit))
    focus_doc = None if focus is None else {"center": focus[0].tolist(), "radiusM": float(focus[1])}
    document = {"schema": SCHEMA, "frame": "capture", "focus": focus_doc, "lods": levels}
    blocks = None
    if focus is None and levels[-1]["lod"] == 1 and bool(ctx.param("detail_blocks", False)):
        blocks = _blocks(ctx, out, levels[-1])
    if blocks is not None:
        document["blocks"] = blocks
    (out / DOCUMENT).write_text(json.dumps(document))
    if focus is None and ctx.recipe == "photo-mesh":
        try:
            import photo_poses

            solved = ctx.input("poses") if target == "real" else None
            photo_poses.write(out, ctx.input("frames_meta.json"), solved, size)
        except Exception as error:
            ctx.log(f"no photo poses: {error}")
    return StageOutcome(
        metrics={
            "lods": len(levels),
            **({} if covered is None else {"lidarCovered": covered}),
            **({} if size is None else {"trueScale": json.dumps(size, sort_keys=True)}),
            **{f"lod{level['lod']}Triangles": int(level["triangles"]) for level in levels},
            **{f"lod{level['lod']}Bytes": int(level["bytes"]) for level in levels},
            **({} if blocks is None else {"blocks": blocks["count"], "blocksS": blocks["seconds"]}),
        }
    )


def _blocks(ctx: StageContext, out: Path, level: dict[str, Any]) -> dict[str, Any] | None:
    """The finest level as detail blocks, one file. The levels are made and paid for, and show
    the same model, so whatever goes wrong here leaves them as they are."""
    started = time.monotonic()
    target = out / "model.blocks"
    try:
        with tempfile.TemporaryDirectory(dir=ctx.work_dir) as folder:
            # The recipe's threads: a container counts its whole host's cores, not its own.
            settings = detail_blocks.Settings(workers=int(ctx.param("threads", 4)))
            tileset = detail_blocks.cut((out / level["file"]).read_bytes(), Path(folder), settings)
            count = block_pack.pack(Path(folder), target)
    except Exception as error:
        target.unlink(missing_ok=True)
        ctx.log(f"no detail blocks: {error!r}"[:300])
        return None
    seconds = round(time.monotonic() - started, 1)
    ctx.log(f"{count} detail blocks in {seconds} s\n{detail_blocks.summary(tileset)}")
    return {
        "file": target.name,
        "triangles": tileset["asset"]["extras"]["sourceTriangles"],
        "bounds": level["bounds"],
        "bytes": target.stat().st_size,
        "count": count,
        "seconds": seconds,
    }


#: Up to this many photos the quick build paints at full resolution (1.1 s a photo); a
#: longer scan would wait too long for its first look.
QUICK_SHARP = 150


def quick(ctx: StageContext) -> StageOutcome:
    """`build` from the LiDAR alone, into `quick`. It is a first look: whatever goes wrong
    here, or a phone without LiDAR, leaves no levels and never stops the full build."""
    reason = None
    if ctx.param("enabled", True) is False:
        reason = "off"
    elif not ctx.has_input(fill_depth.LIDAR):
        reason = "no LiDAR"
    else:
        try:
            if not ctx.has_input("poses"):
                poses = ctx.work_dir / "phone-poses"
                arkit_ingest.phone_cameras(ctx.input("frames_meta.json"), poses)
                ctx = dataclasses.replace(ctx, _inputs={**ctx.inputs, "poses": poses})
            photos = len(sfm._read_images(ctx.input("poses") / "images.bin"))
            if photos > QUICK_SHARP:
                ctx = dataclasses.replace(ctx, params={**ctx.params, "texture_resolution_level": 1})
            return build(ctx, "quick")
        except (ValueError, OSError, RuntimeError) as error:
            reason = f"{type(error).__name__}: {error}"[:300]
    ctx.log(f"no quick build: {reason}")
    out = ctx.output("quick")
    for path in out.iterdir():
        path.unlink()
    (out / DOCUMENT).write_text(
        json.dumps({"schema": SCHEMA, "frame": "capture", "focus": None, "lods": []})
    )
    return StageOutcome(metrics={"lods": 0, "skipped": reason})


def _level(out: Path, lod: int, obj: Path, texture: int | None) -> dict[str, Any]:
    glb = out / f"lod{lod}.glb"
    return {
        "lod": lod,
        "file": glb.name,
        "triangles": glb_triangles(glb),
        "textureMax": texture,
        "bounds": obj_bounds(obj),
        "bytes": glb.stat().st_size,
    }
