"""A scanned place -> a physics-ready MuJoCo scene.

MuJoCo collides every mesh as its convex hull, so a raw scan can't be a collider: a room
would become one solid blob and a table would lose the space under it. This module rebuilds
the place from shapes MuJoCo collides exactly:

- Flat surfaces (floors, walls, table tops in the shell) become thin boxes, merged per
  plane into rectangles. Outer edges snap to the scanned points, so doorways keep their
  measured width instead of the 25 cm grid's.
- Curved or rough shell surfaces become small convex tiles pushed back along their facing.
  Each grid cell is split by facing first, or the two sides of a thin wall cancel out.
- Yards (mostly upward-facing) become a heightfield.
- Each separate object becomes convex parts (CoACD), with mass and friction from its class
  or material, and a free joint when it can move.

Input is plain triangle meshes, Z-up, in metres, so the scene does not depend on how the
scan was built. `from_y_up` converts the web's three.js frame.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import coacd
import fast_simplification
import mujoco
import numpy as np
from numpy.typing import NDArray
from scipy import ndimage
from scipy.interpolate import griddata
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import ConvexHull, QhullError, cKDTree

F = NDArray[np.float64]
Ix = NDArray[np.int64]
Patch = tuple[F, F, float, float, Ix]  # points, facing, offset, area, face ids

coacd.set_log_level("error")

CELL = 0.25  # m, tile and plane grid
BACK = 0.05  # m, how far solids extend behind a scanned surface
PLANE_RMS = 0.012  # m, a cell this flat counts as planar (phone LiDAR noise is ~4-5 mm)
SAME_NORMAL = np.cos(np.radians(6))
PLANE_FACE_COS = np.cos(np.radians(25))  # every face of a planar patch is this close to its fit
SAME_OFFSET = 0.025  # m
EDGE_PCT = 97.0  # percentile of edge-cell points that marks a scanned edge
SNAP_MIN = 0.03  # m, an edge cell this much short of its grid line is a real edge
PLANE_NEAR = 0.015  # m, a leftover face this close to a plane is on it (~3x scan noise)
UP = np.array([0.0, 0.0, 1.0])
GRAVITY_SNAP = np.radians(4)  # below a 1:12 ramp (4.8 deg), above patch-normal noise (~1.5 deg)
WALL_SNAP = np.radians(8)
SLIVER_M2 = 2e-4  # m2, a face this small has a meaningless normal
EDGE_MAX = 0.12  # m, longer triangle edges are split so every 25 cm cell a face crosses sees it
WELD = 0.02  # m, separately sent scan chunks meet to about this
STRAY_M2 = 0.03  # m2, a loose fragment smaller than this is a stray depth reading, not a thing
STRAY_GAP = 0.05  # m, and it floats at least this far from everything else
POST_MAX = 0.3  # m, a leftover piece no thicker than this may be a leg or a rail
PLANE_MIN_AREA = 0.1  # m2; smaller planes dissolve back into faces (corner mixtures)

# Typical masses beat volume x density for hollow furniture. kg.
CLASS_MASS = {
    "chair": 7.0,
    "stool": 4.0,
    "table": 20.0,
    "desk": 30.0,
    "sofa": 45.0,
    "couch": 45.0,
    "bed": 60.0,
    "box": 3.0,
    "crate": 5.0,
    "basket": 0.6,
    "bin": 2.0,
    "lamp": 3.0,
    "plant": 4.0,
    "cushion": 0.5,
    "bag": 1.0,
    "door": 25.0,
    "shelf": 25.0,
    "rock": 40.0,
    "log": 30.0,
}
# Effective density for things without a class, kg/m^3 of hull volume, and sliding friction.
MATERIAL = {
    "wood": (600.0, 0.5),
    "plastic": (900.0, 0.4),
    "metal": (2000.0, 0.35),
    "fabric": (150.0, 0.8),
    "stone": (2400.0, 0.7),
    "soil": (1500.0, 0.9),
    "glass": (2500.0, 0.3),
    "rubber": (1100.0, 1.0),
    None: (300.0, 0.6),
}
SHELL_FRICTION = 0.8  # as the `shell` class in to_mjcf


@dataclass
class SceneObject:
    id: str
    vertices: F
    faces: Ix
    movable: bool = True
    cls: str | None = None
    material: str | None = None
    #: Part of the building (a wall, the floor): never moves, and is solid where its surface is.
    shell: bool = False
    #: The boxes it was made of, each its 8 corners. Exact solids, so they are used as they are
    #: when the object has no mesh, or its mesh is unusable.
    boxes: list[F] = field(default_factory=list)


@dataclass
class Report:
    shell_faces: int = 0
    plane_boxes: int = 0
    tiles: int = 0
    heightfield: bool = False
    holes_filled_m2: float = 0.0
    stray_faces: int = 0
    objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    overlaps: list[dict[str, Any]] = field(default_factory=list)
    settle_moved_m: dict[str, float] = field(default_factory=dict)
    lifted_m: dict[str, float] = field(default_factory=dict)
    fell_through: list[str] = field(default_factory=list)
    seconds: dict[str, float] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.fell_through and not [o for o in self.overlaps if o["depth_m"] > 0.03]


@dataclass
class Bundle:
    mjcf: str
    manifest: dict[str, Any]
    report: Report

    def mjb(self) -> bytes:
        m = mujoco.MjModel.from_xml_string(self.mjcf)
        buf = np.zeros(mujoco.mj_sizeModel(m), np.uint8)
        mujoco.mj_saveModel(m, None, buf)
        return buf.tobytes()

    def manifest_json(self) -> str:
        return json.dumps(self.manifest, separators=(",", ":"))


def from_y_up(v: F) -> F:
    """three.js / glTF (Y up, metres) -> this module's Z up, keeping handedness."""
    v = np.asarray(v, np.float64)
    return np.stack([v[:, 0], -v[:, 2], v[:, 1]], 1)


def refine(v: F, f: Ix, edge: float = EDGE_MAX) -> tuple[F, Ix]:
    """Split triangles at the middle of their longest edge until none is longer than `edge`. A
    modelled wall is two triangles, and the plane grid needs to see it in every cell it spans.
    Halving the longest edge keeps the pieces well shaped. Edges aren't matched between
    neighbours: only positions and facings are read from the result."""
    v, tri = np.asarray(v, np.float64), np.asarray(f, np.int64)
    size = np.linalg.norm(v[tri] - v[np.roll(tri, -1, axis=1)], axis=2)
    todo = size.max(axis=1) > edge if len(tri) else np.zeros(0, bool)
    if not todo.any():
        return v, tri
    done, work = [v[tri[~todo]]], v[tri[todo]]
    while len(work):
        size = np.linalg.norm(work - np.roll(work, -1, axis=1), axis=2)
        k = size.argmax(axis=1)
        long = size[np.arange(len(k)), k] > edge
        done.append(work[~long])
        work, k = work[long], k[long]
        i = np.arange(len(k))
        a, b, c = work[i, k], work[i, (k + 1) % 3], work[i, (k + 2) % 3]
        m = (a + b) / 2
        work = np.concatenate([np.stack([a, m, c], 1), np.stack([m, b, c], 1)])
    points = np.concatenate(done).reshape(-1, 3)
    return points, np.arange(len(points)).reshape(-1, 3)


def drop_stray(v: F, f: Ix, report: Report) -> Ix:
    """Leave out loose fragments: a depth reading seen once floats free of every surface, and as
    a solid it blocks a gap that is open. Only a fragment both tiny and clear of everything else
    goes; a cup on a table touches the table, and a patch of floor between holes is near floor."""
    if not len(f):
        return f
    _, weld = np.unique(np.round(v / WELD).astype(np.int64), axis=0, return_inverse=True)
    part = _pieces(weld.ravel()[f])
    centers, _, area = _face_data(v, f)
    small = np.flatnonzero(np.bincount(part, area) < STRAY_M2)
    loose = np.isin(part, small)
    if not loose.any() or loose.all():
        return f
    # Distance to other surfaces, not only to the big ones: a run of small patches is a surface.
    points = np.concatenate([centers, v[f].reshape(-1, 3)])
    owner = np.concatenate([part, np.repeat(part, 3)])
    tree = cKDTree(points)
    drop = np.zeros(len(f), bool)
    for p in np.unique(part[loose]):
        mine = np.flatnonzero(part == p)
        near = tree.query_ball_point(np.unique(v[f[mine]].reshape(-1, 3), axis=0), STRAY_GAP)
        others = {int(o) for hits in near for o in owner[hits]} - {int(p)}
        if not others:
            drop[mine] = True
    report.stray_faces += int(drop.sum())
    return f[~drop]


# Shell ---------------------------------------------------------------------------------


def _face_data(v: F, f: Ix) -> tuple[F, F, F]:
    tri = v[f]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area2 = np.linalg.norm(cross, axis=1)
    keep = area2 > 1e-12
    n = np.zeros_like(cross)
    n[keep] = cross[keep] / area2[keep, None]
    return tri.mean(1), n, area2 / 2


def _groups(centers: F, normals: F) -> list[Ix]:
    """Faces per grid cell, split by facing (dot > 0.5 with the group's first face)."""
    key = np.floor(centers / CELL).astype(np.int64)
    order = np.lexsort(key.T[::-1])
    k = key[order]
    cut = np.flatnonzero(np.any(np.diff(k, axis=0) != 0, axis=1)) + 1
    out: list[Ix] = []
    for cell in np.split(order, cut):
        rest = cell
        while len(rest):
            seed = normals[rest[0]]
            same = normals[rest] @ seed > 0.5
            out.append(rest[same])
            rest = rest[~same]
    return out


def _plane(points: F) -> tuple[F, float, float]:
    c = points.mean(0)
    _, s, vt = np.linalg.svd(points - c, full_matrices=False)
    n = vt[2]
    rms = float(s[2] / np.sqrt(max(len(points), 1)))
    return n, float(n @ c), rms


def _gravity_snap(n: F) -> F:
    """Scans know which way is down (phone IMU). Floors, tabletops and ceilings within
    GRAVITY_SNAP of level are level, and walls within it of plumb are plumb; noise at a corner
    would otherwise tilt a strip of floor or wall by a few degrees."""
    z = float(n @ UP)
    if abs(z) > np.cos(GRAVITY_SNAP):
        return UP * np.sign(z)
    if abs(z) < np.sin(GRAVITY_SNAP):
        h = n - UP * z
        return h / np.linalg.norm(h)
    return n


def _snap_walls(patches: list[Patch]) -> list[Patch]:
    """Walls of a room share a few directions. Cluster plumb patches by heading (area-weighted,
    biggest first, opposite faces together) and give each cluster its mean heading, so a 3 deg
    wobble from noise doesn't split one wall into strips 10 cm apart at its ends."""
    plumb = [k for k, p in enumerate(patches) if abs(p[1][2]) < 1e-9]
    if not plumb:
        return patches
    ang = np.array([np.arctan2(patches[k][1][1], patches[k][1][0]) % np.pi for k in plumb])
    wt = np.array([len(patches[k][0]) for k in plumb], float)
    heading = np.full(len(plumb), np.nan)
    todo = np.ones(len(plumb), bool)
    while todo.any():
        seed = ang[todo][np.argmax(wt[todo])]
        diff = (ang - seed + np.pi / 2) % np.pi - np.pi / 2
        take = todo & (np.abs(diff) < WALL_SNAP)
        heading[take] = seed + np.average(diff[take], weights=wt[take])
        todo &= ~take
    out = list(patches)
    for k, h in zip(plumb, heading, strict=True):
        pts, n, _, a, g = patches[k]
        m = np.array([np.cos(h), np.sin(h), 0.0])
        m = m if m @ n > 0 else -m
        out[k] = (pts, m, float(np.median(pts @ m)), a, g)
    return out


def _basis(n: F) -> tuple[F, F]:
    a = UP if abs(n @ UP) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(n, a)
    u /= np.linalg.norm(u)
    return u, np.cross(n, u)


def _rectangles(occ: NDArray[np.bool_]) -> list[tuple[int, int, int, int]]:
    """Greedy cover of occupied cells by maximal rectangles: (i0, j0, i1, j1) exclusive."""
    occ = occ.copy()
    rects = []
    for i in range(occ.shape[0]):
        j = 0
        while j < occ.shape[1]:
            if not occ[i, j]:
                j += 1
                continue
            j1 = j
            while j1 < occ.shape[1] and occ[i, j1]:
                j1 += 1
            i1 = i + 1
            while i1 < occ.shape[0] and occ[i1, j:j1].all():
                i1 += 1
            occ[i:i1, j:j1] = False
            rects.append((i, j, i1, j1))
            j = j1
    return rects


def _cell_edges(uv: F, ij: Ix, occ: NDArray[np.bool_], lo: F) -> NDArray[np.float64]:
    """Per cell and side (low u, high u, low w, high w): where the scanned surface ends, if the
    neighbour that way is empty and the surface stops at least SNAP_MIN short of the grid line;
    NaN where the side stays on the grid. Known limit: the inside corner of an opening (where a
    lintel meets a jamb) resolves only to the 25 cm grid."""
    shape = occ.shape
    ext = np.full((*shape, 4), np.nan)
    flat = ij[:, 0] * shape[1] + ij[:, 1]
    order = np.argsort(flat, kind="stable")
    cuts = np.flatnonzero(np.diff(flat[order])) + 1
    pad = np.pad(occ, 1)
    for run in np.split(order, cuts):
        i, j = ij[run[0]]
        if len(run) < 8:
            continue
        g0 = lo + np.array([i, j]) * CELL
        for side, (axis, hi, ni, nj) in enumerate(
            ((0, False, -1, 0), (0, True, 1, 0), (1, False, 0, -1), (1, True, 0, 1))
        ):
            if pad[i + 1 + ni, j + 1 + nj]:
                continue
            q = float(np.percentile(uv[run, axis], EDGE_PCT if hi else 100 - EDGE_PCT))
            line = g0[axis] + (CELL if hi else 0.0)
            if abs(line - q) >= SNAP_MIN:
                ext[i, j, side] = q
    return ext


def _split_mixed(
    ext: NDArray[np.float64], r: tuple[int, int, int, int]
) -> list[tuple[int, int, int, int]]:
    """Split a rectangle until each side wholly snaps or wholly stays on the grid, so a door
    jamb next to a lintel still ends where the scan ends."""
    i0, j0, i1, j1 = r
    sides = (
        np.isfinite(ext[i0, j0:j1, 0]),
        np.isfinite(ext[i1 - 1, j0:j1, 1]),
        np.isfinite(ext[i0:i1, j0, 2]),
        np.isfinite(ext[i0:i1, j1 - 1, 3]),
    )
    for side, along_j in zip(sides, (True, True, False, False), strict=True):
        if side.any() and not side.all():
            k = int(np.flatnonzero(side != side[0])[0])
            if along_j:
                return _split_mixed(ext, (i0, j0, i1, j0 + k)) + _split_mixed(
                    ext, (i0, j0 + k, i1, j1)
                )
            return _split_mixed(ext, (i0, j0, i0 + k, j1)) + _split_mixed(ext, (i0 + k, j0, i1, j1))
    return [r]


def _quat_from_axes(u: F, w: F, n: F) -> list[float]:
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.stack([u, w, n], 1).ravel())
    return [float(x) for x in q]


def _inside(p: F, boxes: list[dict[str, Any]], margin: float) -> NDArray[np.bool_]:
    """Which points lie inside any of the boxes, grown by margin."""
    hit = np.zeros(len(p), bool)
    for b in boxes:
        r = np.zeros(9)
        mujoco.mju_quat2Mat(r, np.asarray(b["quat"], float))
        local = (p - np.asarray(b["pos"], float)) @ r.reshape(3, 3)
        hit |= np.all(np.abs(local) <= np.asarray(b["size"], float) + margin, axis=1)
    return hit


def _plane_boxes(
    pts: F, n: F, d: float, floor: bool, report: Report, back: float = BACK
) -> list[dict[str, Any]]:
    u, w = _basis(n)
    uv = np.stack([pts @ u, pts @ w], 1)
    lo = np.floor(uv.min(0) / CELL) * CELL
    ij = np.floor((uv - lo) / CELL).astype(int)
    shape = ij.max(0) + 1
    occ = np.zeros(shape, bool)
    occ[ij[:, 0], ij[:, 1]] = True
    before = occ.sum()
    # Fill scan holes: enclosed gaps of at most 2 x 2 cells. A doorway reaches the plane's edge
    # and a window is larger, so both stay open. The floor gets every enclosed hole filled: a
    # robot must never drop through it.
    gaps, _ = ndimage.label(~occ)
    edge = set(np.unique(np.concatenate([gaps[0], gaps[-1], gaps[:, 0], gaps[:, -1]])))
    for k, sl in enumerate(ndimage.find_objects(gaps), start=1):
        if k in edge or sl is None:
            continue
        small = sl[0].stop - sl[0].start <= 2 and sl[1].stop - sl[1].start <= 2
        if floor or small:
            occ[sl] |= gaps[sl] == k
    report.holes_filled_m2 += float((occ.sum() - before) * CELL * CELL)
    # Outer edges snap to where the scan ends; inner edges stay on the grid.
    boxes = []
    ext = _cell_edges(uv, ij, occ, lo)
    rects = [q for r in _rectangles(occ) for q in _split_mixed(ext, r)]
    for i0, j0, i1, j1 in rects:
        a = lo + np.array([i0, j0]) * CELL
        b = lo + np.array([i1, j1]) * CELL
        for vals, corner, axis, use in (
            (ext[i0, j0:j1, 0], a, 0, np.min),
            (ext[i1 - 1, j0:j1, 1], b, 0, np.max),
            (ext[i0:i1, j0, 2], a, 1, np.min),
            (ext[i0:i1, j1 - 1, 3], b, 1, np.max),
        ):
            if np.isfinite(vals).all():
                corner[axis] = float(use(vals))
        size = np.maximum((b - a) / 2, 0.005)
        mid = (a + b) / 2
        centre = u * mid[0] + w * mid[1] + n * (d - back / 2)
        boxes.append(
            {
                "type": "box",
                "pos": [round(float(x), 4) for x in centre],
                "quat": _quat_from_axes(u, w, n),
                "size": [round(float(size[0]), 4), round(float(size[1]), 4), back / 2],
            }
        )
    return boxes


def _heightfield(v: F, f: Ix, report: Report, res: float = 0.05) -> dict[str, Any]:
    p = v[np.unique(f)]
    lo, hi = p[:, :2].min(0), p[:, :2].max(0)
    nx, ny = (np.ceil((hi - lo) / res).astype(int) + 1).tolist()
    gx, gy = np.meshgrid(np.linspace(lo[0], hi[0], nx), np.linspace(lo[1], hi[1], ny))
    z = griddata(p[:, :2], p[:, 2], (gx, gy), method="linear")
    hole = np.isnan(z)
    report.holes_filled_m2 += float(hole.sum() * res * res)
    if hole.any():
        z[hole] = griddata(p[:, :2], p[:, 2], (gx[hole], gy[hole]), method="nearest")
    zlo, zhi = float(z.min()), float(z.max())
    span = max(zhi - zlo, 1e-3)
    return {
        "type": "hfield",
        "nrow": ny,
        "ncol": nx,
        "pos": [float((lo[0] + hi[0]) / 2), float((lo[1] + hi[1]) / 2), zlo],
        "size": [float((hi[0] - lo[0]) / 2), float((hi[1] - lo[1]) / 2), span, 0.3],
        "elevation": [round(float(x), 4) for x in ((z - zlo) / span).ravel()],
    }


def build_shell(v: F, f: Ix, report: Report, ground: bool = True) -> list[dict[str, Any]]:
    v, f = refine(v, f)
    centers, normals, area = _face_data(v, f)
    report.shell_faces += len(f)
    up_share = float(area[normals @ UP > 0.7].sum() / max(area.sum(), 1e-9))
    if ground and up_share > 0.85 and np.ptp(v[:, 2]) < 0.3 * max(np.ptp(v[:, 0]), np.ptp(v[:, 1])):
        report.heightfield = True
        steep = np.flatnonzero(normals @ UP <= 0.7)
        geoms: list[dict[str, Any]] = [_heightfield(v, f, report)]
        return geoms + _tiles(v, f, steep, centers, normals, report)

    patches: list[Patch] = []
    rough: list[Ix] = []
    for g in _groups(centers, normals):
        pts = v[f[g]].reshape(-1, 3)
        if len(g) < 2:
            rough.append(g)
            continue
        # Facing from the faces themselves (area-weighted), not a point fit: a point fit over a
        # narrow strip (a door jamb, a step edge) can tilt freely across the strip.
        n = (normals[g] * area[g, None]).sum(0)
        if np.linalg.norm(n) < 1e-9:
            rough.append(g)
            continue
        n = _gravity_snap(n / np.linalg.norm(n))
        h = pts @ n
        d, rms = float(np.median(h)), float(np.sqrt(np.mean((h - h.mean()) ** 2)))
        # A patch is planar only if its fit is tight AND every face agrees with the fit; a few
        # faces straddling an edge fit a plane well but at a made-up tilt.
        cos = normals[g] @ n
        agree = bool(np.average(cos > PLANE_FACE_COS, weights=area[g]) > 0.75)
        agree &= bool(area[g].sum() > 0.1 * CELL * CELL)
        (
            patches.append((pts, n, d, float(area[g].sum()), g))
            if rms < PLANE_RMS and agree
            else rough.append(g)
        )
    patches = _snap_walls(patches)
    patches.sort(key=lambda p: -len(p[0]))  # clean, big patches seed the planes
    # Merge patches into planes: same facing, and the patch centre lies on the plane so far.
    # The plane is the running mean of its members, so one patch's tilt can't swing it.
    planes: list[list[int]] = []
    sums: list[list[F]] = []  # [sum of normals, sum of centres]
    for k, (pts, n, *_) in enumerate(patches):
        c = pts.mean(0)
        for pl, (ns, cs) in zip(planes, sums, strict=True):
            n0 = ns / np.linalg.norm(ns)
            if n @ n0 > SAME_NORMAL and abs(n0 @ (c - cs / len(pl))) < SAME_OFFSET:
                pl.append(k)
                ns += n
                cs += c
                break
        else:
            planes.append([k])
            sums.append([n.copy(), c.copy()])
    # A small plane is usually a mixture where two surfaces meet; its faces go back to the pool.
    keep = [i for i, pl in enumerate(planes) if sum(patches[k][3] for k in pl) >= PLANE_MIN_AREA]
    for i in sorted(set(range(len(planes))) - set(keep)):
        rough += [patches[k][4] for k in planes[i]]
    planes, sums = [planes[i] for i in keep], [sums[i] for i in keep]
    # Second pass, per face: a face left over (half a cell cut by the grid, a hole's rim, a
    # noisy face) joins the nearest plane it lies on and faces the same side of. Only what is
    # truly off every plane becomes tiles.
    left = np.concatenate(rough) if rough else np.zeros(0, np.int64)
    if planes and len(left):
        n0 = np.array([ns / np.linalg.norm(ns) for ns, _ in sums])
        d0 = np.array([n0[i] @ (cs / len(planes[i])) for i, (_, cs) in enumerate(sums)])
        dist = np.abs(centers[left] @ n0.T - d0)
        # Faces facing another way stay off the plane (a door jamb beside a wall), except slivers,
        # whose facing is noise.
        sliver = area[left] < SLIVER_M2
        dist[(normals[left] @ n0.T < 0.5) & ~sliver[:, None]] = np.inf
        dist[normals[left] @ n0.T < -0.5] = np.inf  # never the far side of a thin wall
        # Only within the area where the plane was already seen (plus a cell): an infinite
        # plane would otherwise sweep up faces wherever it happens to pass.
        for i, pl in enumerate(planes):
            near = np.flatnonzero(dist[:, i] < PLANE_NEAR)
            if not len(near):
                continue
            u, w = _basis(n0[i])
            seen = np.concatenate([patches[k][0] for k in pl])
            suv = np.stack([seen @ u, seen @ w], 1)
            cand = centers[left[near]]
            cuv = np.stack([cand @ u, cand @ w], 1)
            out = np.any((cuv < suv.min(0) - CELL) | (cuv > suv.max(0) + CELL), axis=1)
            dist[near[out], i] = np.inf
        best = dist.argmin(1)
        hit = dist[np.arange(len(left)), best] < PLANE_NEAR
        for i in np.unique(best[hit]):
            g = left[hit & (best == i)]
            patches.append((v[f[g]].reshape(-1, 3), n0[i], float(d0[i]), float(area[g].sum()), g))
            planes[i].append(len(patches) - 1)
        left = left[~hit]
    ups = [i for i, pl in enumerate(planes) if patches[pl[0]][1] @ UP > 0.95]
    floor_i = (
        min(ups, key=lambda i: float(np.mean([patches[k][2] for k in planes[i]]))) if ups else -1
    )
    fits = []
    for pl in planes:
        pts = np.concatenate([patches[k][0] for k in pl])
        n = np.mean([patches[k][1] for k in pl], 0)
        n /= np.linalg.norm(n)
        fits.append((pts, n, float(np.median(pts @ n)), pts.min(0), pts.max(0)))
    shell: list[dict[str, Any]] = []
    for i, (pts, n, d, lo, hi) in enumerate(fits):
        # A solid goes BACK behind its surface, but never out through the far side of a thin
        # thing (a 2 cm slab, a shelf): stop halfway to an opposite-facing plane behind it.
        back = BACK
        for j, (_, n2, d2, lo2, hi2) in enumerate(fits):
            gap = d + d2
            if (
                j != i
                and n @ n2 < -0.95
                and 0 < gap < 2 * back
                and np.all(lo2 <= hi + back)
                and np.all(lo <= hi2 + back)
            ):
                back = max(gap / 2, 0.005)
        shell += _plane_boxes(pts, n, d, i == floor_i, report, back)
    report.plane_boxes += len(shell)
    # A leftover face inside a plane box is already solid (the edge strip of a thin slab).
    left = left[~_inside(centers[left], shell, margin=0.01)]
    tiles = _tiles(v, f, left, centers, normals, report)
    return shell + tiles


def _posts(v: F, f: Ix, faces: Ix, normals: F) -> tuple[list[F], Ix]:
    """Thin upright or lying things seen from around (a desk foot, a table leg, a rail): solid
    from skin to skin, cut into pieces along their length. As tiles each side would be padded
    behind its own noisy facing, and stick out of the far side by up to 3 cm."""
    piece = _pieces(np.unique(np.round(v[f[faces]].reshape(-1, 3) / WELD).astype(np.int64), axis=0,
                              return_inverse=True)[1].reshape(-1, 3))  # fmt: skip
    solids: list[F] = []
    rest: list[Ix] = []
    for k in range(int(piece.max()) + 1):
        g = faces[piece == k]
        corners = v[f[g]]
        points = corners.reshape(-1, 3)
        size = np.ptp(points, axis=0)
        long = int(size.argmax())
        if np.sort(size)[1] > POST_MAX or size[long] < 2 * np.sort(size)[1]:
            rest.append(g)
            continue
        n = max(1, round(float(size[long]) / CELL))
        lo = points[:, long].min()
        at = np.clip((corners.mean(1)[:, long] - lo) / size[long] * n, 0, n - 1).astype(int)
        for i in range(n):
            part = g[at == i]
            if not len(part):
                continue
            area = np.linalg.norm(np.cross(*np.moveaxis(np.diff(v[f[part]], axis=1), 1, 0)), axis=1)
            facing = (normals[part] * area[:, None]).sum(0)
            facing[long] = 0.0
            # One-sided: a strip of a wall, not a thing with an inside.
            if (
                np.linalg.norm(facing) > 0.35 * area.sum()
                or not _hulls([v[f[part]].reshape(-1, 3)])[0]
            ):
                rest.append(part)
                continue
            solids.append(np.unique(v[f[part]].reshape(-1, 3), axis=0))
    return solids, np.concatenate(rest) if rest else faces[:0]


def _tiles(v: F, f: Ix, faces: Ix, centers: F, normals: F, report: Report) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not len(faces):
        return out
    posts, faces = _posts(v, f, faces, normals)
    # `solid` tells the viewer it is no patch with a padded back, so it is drawn whole.
    out += [
        {"type": "mesh", "solid": True, "vertices": [round(float(x), 4) for x in p.ravel()]}
        for p in posts
    ]
    for g in _groups(centers[faces], normals[faces]):
        g = faces[g]
        n = normals[g].mean(0)
        n /= np.linalg.norm(n) + 1e-12
        pts = v[f[g]].reshape(-1, 3)
        both = np.concatenate([pts, pts - n * BACK])
        if np.linalg.matrix_rank(both - both.mean(0), tol=1e-4) < 3:
            continue
        out.append({"type": "mesh", "vertices": [round(float(x), 4) for x in both.ravel()]})
    report.tiles += len(out)
    return out


# Objects -------------------------------------------------------------------------------


def _hulls(points: Sequence[F]) -> tuple[list[F], float]:
    """The parts that have a volume, and the volume of them together."""
    out, volume = [], 0.0
    for p in points:
        if len(p) < 4 or np.linalg.matrix_rank(p - p.mean(0), tol=1e-4) < 3:
            continue
        try:
            volume += float(ConvexHull(p).volume)
        except QhullError:
            continue
        out.append(p)
    return out, volume


def _weld(v: F, f: Ix) -> Ix:
    """Faces by corner position (to 1 mm), so triangles stored apart share their corners."""
    _, weld = np.unique(np.round(v, 3), axis=0, return_inverse=True)
    out: Ix = weld.ravel()[f]
    return out


def _pieces(w: Ix) -> Ix:
    """Which connected piece each face belongs to, 0, 1, ..."""
    n = int(w.max()) + 1
    pairs = np.concatenate([w[:, :2], w[:, 1:]])
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
    _, label = connected_components(graph, directed=False)
    out: Ix = np.unique(label[w[:, 0]], return_inverse=True)[1].ravel()
    return out


def is_closed(v: F, f: Ix) -> bool:
    """Every edge has a triangle on both sides, with corners welded at 1 mm."""
    w = _weld(v, f)
    w = w[(w[:, 0] != w[:, 1]) & (w[:, 1] != w[:, 2]) & (w[:, 0] != w[:, 2])]
    if not len(w):
        return False
    edges = np.sort(np.concatenate([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]]), axis=1)
    return bool(np.all(np.unique(edges, axis=0, return_counts=True)[1] % 2 == 0))


def _under(xml: str, xy: F, z: float) -> F:
    """Height of the first surface straight up from z at each point; inf where there is none."""
    m = mujoco.MjModel.from_xml_string(xml)
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    gid = np.zeros(1, np.int32)
    up = np.array([0.0, 0.0, 1.0])
    hit = [mujoco.mj_ray(m, d, np.array([x, y, z]), up, None, 1, -1, gid) for x, y in xy]
    return np.array([h if h >= 0 else np.inf for h in hit])


def blocked_under(v: F, f: Ix, hulls: list[F], grid: int = 24) -> float:
    """How much of the open space beneath an object its solid parts fill in: 0 for a table whose
    legs and top stay apart, near 1 when they became one block. Measured by looking straight up
    from the floor at a grid of points, at the scanned surface and at the solid parts."""
    lo, hi = v.min(0), v.max(0)
    gx, gy = np.meshgrid(*(np.linspace(lo[k], hi[k], grid + 2)[1:-1] for k in (0, 1)))
    xy = np.stack([gx.ravel(), gy.ravel()], 1)
    z = float(lo[2]) - 0.01
    mesh = f'<mesh name="m" inertia="shell" vertex="{_v(v.ravel())}" face="{_i(f.ravel())}"/>'
    parts = "".join(f'<mesh name="p{k}" vertex="{_v(h.ravel())}"/>' for k, h in enumerate(hulls))
    geoms = "".join(f'<geom type="mesh" mesh="p{k}"/>' for k in range(len(hulls)))
    # MuJoCo re-centres a mesh on its middle; the geom that uses it puts it back.
    doc = "<mujoco><asset>{}</asset><worldbody>{}</worldbody></mujoco>"
    real = _under(doc.format(mesh, '<geom type="mesh" mesh="m"/>'), xy, z)
    solid = _under(doc.format(parts, geoms), xy, z)
    space = np.isfinite(real) & (real > 0.1)  # open beneath by more than 10 cm
    if space.sum() < 0.05 * len(xy):
        return 0.0
    return float(np.mean(solid[space] < real[space] - 0.05))


def _i(x: Ix) -> str:
    return " ".join(str(int(a)) for a in x)


#: CoACD settings, tried in turn until the space beneath the object stays open. The first is a
#: light search: 16 s instead of 34 s on an open bin, 4 instead of 12 on a scanned table, with the
#: same fit.
SEARCH: tuple[dict[str, Any], ...] = (
    {
        "threshold": 0.04,
        "max_convex_hull": 32,
        "preprocess_resolution": 50,
        "mcts_iterations": 60,
        "mcts_nodes": 10,
        "mcts_max_depth": 2,
    },
    {"threshold": 0.02, "max_convex_hull": 64},
)
UNDER_MAX = 0.05


def _convex_pieces(v: F, f: Ix) -> tuple[list[F], Ix]:
    """Pieces that are convex as they stand (a modelled leg, a tabletop), each its own exact
    solid, and the faces of the rest. Most modelled objects are only such pieces, and skip a
    search that takes seconds an object."""
    piece = _pieces(_weld(v, f))
    if piece.max() >= 64:  # a noisy mesh in crumbs, not an object made of parts
        return [], f
    hulls, rest = [], []
    for k in range(int(piece.max()) + 1):
        g = f[piece == k]
        p = np.unique(v[g].reshape(-1, 3), axis=0)
        tri = v[g] - p.mean(0)
        volume = abs(float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum()))
        solid, whole = _hulls([p])
        if solid and is_closed(v, g) and volume / 6 > 0.98 * whole:
            hulls.append(p)
        else:
            rest.append(g)
    return hulls, np.concatenate(rest) if rest else f[:0]


def _decompose(v: F, f: Ix, info: dict[str, Any]) -> tuple[list[F], float]:
    used = np.unique(f)
    v, f = v[used], np.searchsorted(used, f)
    best: tuple[float, list[F], float] | None = None
    for settings in SEARCH:
        parts = coacd.run_coacd(
            coacd.Mesh(np.asarray(v, np.float64), np.asarray(f, np.int64)),
            seed=1,
            **settings,
        )
        hulls, volume = _hulls([np.asarray(p[0], np.float64) for p in parts])
        if not hulls:
            continue
        blocked = blocked_under(v, f, hulls)
        if best is None or blocked < best[0]:
            best = (blocked, hulls, volume)
        if blocked <= UNDER_MAX:
            break
    if best is None:
        return [], 0.0
    info["blocked_under"] = round(best[0], 3)
    return best[1], best[2]


def _box_corners(g: dict[str, Any]) -> F:
    r = np.zeros(9)
    mujoco.mju_quat2Mat(r, np.asarray(g["quat"], float))
    signs = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float)
    corners: F = signs * np.asarray(g["size"], float) @ r.reshape(3, 3).T
    return corners + np.asarray(g["pos"], float)


def _shell_parts(o: SceneObject, v: F, f: Ix, report: Report) -> list[F]:
    """A modelled wall or floor as solids along its surface. Ground stays convex tiles here: a
    heightfield can't belong to an object the person may move or hide."""
    parts = [
        _box_corners(g) if g["type"] == "box" else np.reshape(g["vertices"], (-1, 3))
        for g in build_shell(v, f, report, ground=False)
    ]
    return _hulls(parts)[0]


def build_object(o: SceneObject, report: Report, max_faces: int = 3000) -> dict[str, Any]:
    t0 = time.time()
    v, f = np.asarray(o.vertices, np.float64), np.asarray(o.faces, np.int64)
    info: dict[str, Any] = {"faces_in": len(f)}
    usable = len(f) > 0 and float(_face_data(v, f)[2].sum()) > 1e-4
    hulls: list[F] = []
    volume = 0.0
    if usable:
        info["closed"] = is_closed(v, f)
        if o.shell:
            hulls = _shell_parts(o, v, f, report)
        else:
            if len(f) > max_faces:
                small, faces = fast_simplification.simplify(
                    v.astype(np.float32),
                    f.astype(np.int32),
                    target_reduction=1 - max_faces / len(f),
                )
                v, f = np.asarray(small, np.float64), np.asarray(faces, np.int64)
            exact, rest = _convex_pieces(v, f)
            parts = _decompose(v, rest, info)[0] if len(rest) else []
            hulls, volume = _hulls(exact + parts)
    if not hulls:
        hulls, volume = _hulls(o.boxes)
        info["from_boxes"] = True
    density, friction = MATERIAL.get(o.material, MATERIAL[None])
    if o.shell:
        friction = max(friction, SHELL_FRICTION)
    mass = CLASS_MASS.get((o.cls or "").lower(), density * volume)
    mass = float(np.clip(mass, 0.05, 200.0))
    report.objects[o.id] = {
        "parts": len(hulls),
        "mass_kg": round(mass, 2),
        **info,
        "seconds": round(time.time() - t0, 2),
    }
    return {
        "id": o.id,
        "movable": o.movable and not o.shell and bool(hulls),
        "mass": round(mass, 3),
        "friction": friction,
        "parts": [[round(float(x), 4) for x in h.ravel()] for h in hulls],
    }


# Model ---------------------------------------------------------------------------------


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "_-" else "_" for c in name)


def to_mjcf(
    manifest: dict[str, Any],
    extra_bodies: str = "",
    extra_actuators: str = "",
    offsets: dict[str, list[float]] | None = None,
    hidden: set[str] | None = None,
) -> str:
    """Manifest -> MJCF. The web Worker builds the same XML from the same manifest."""
    assets, world = [], []
    for k, g in enumerate(manifest["shell"]):
        if g["type"] == "box":
            world.append(
                f'<geom class="shell" type="box" pos="{_v(g["pos"])}" '
                f'quat="{_v(g["quat"])}" size="{_v(g["size"])}"/>'
            )
        elif g["type"] == "mesh":
            assets.append(f'<mesh name="s{k}" vertex="{_v(g["vertices"])}"/>')
            world.append(f'<geom class="shell" type="mesh" mesh="s{k}"/>')
        else:
            assets.append(
                f'<hfield name="h{k}" nrow="{g["nrow"]}" ncol="{g["ncol"]}" '
                f'size="{_v(g["size"])}" elevation="{_v(g["elevation"])}"/>'
            )
            world.append(f'<geom class="shell" type="hfield" hfield="h{k}" pos="{_v(g["pos"])}"/>')
    for o in manifest["objects"]:
        if hidden and o["id"] in hidden:
            continue
        name = _safe(o["id"])
        off = (offsets or {}).get(o["id"], [0, 0, 0, 0, 0, 0, 1])
        quat = [off[6], off[3], off[4], off[5]]  # three.js xyzw -> MuJoCo wxyz
        geoms = []
        each = o["mass"] / max(len(o["parts"]), 1)
        for p, part in enumerate(o["parts"]):
            assets.append(f'<mesh name="{name}_{p}" vertex="{_v(part)}"/>')
            geoms.append(
                f'<geom type="mesh" mesh="{name}_{p}" mass="{each:.4f}" '
                f'friction="{o["friction"]} .005 .0001"/>'
            )
        joint = "<freejoint/>" if o["movable"] and o["parts"] else ""
        world.append(
            f'<body name="obj:{name}" pos="{_v(off[:3])}" quat="{_v(quat)}">'
            f"{joint}{''.join(geoms)}</body>"
        )
    return (
        '<mujoco model="worldops place"><compiler angle="radian"/>'
        '<option timestep="0.002" integrator="implicitfast"/>'
        '<default><default class="shell"><geom friction="0.8 .005 .0001" rgba=".7 .7 .7 1"/>'
        "</default></default>"
        f"<asset>{''.join(assets)}</asset><worldbody>{''.join(world)}{extra_bodies}</worldbody>"
        f"<actuator>{extra_actuators}</actuator></mujoco>"
    )


def _num(a: float) -> str:
    """4 decimals, trailing zeros cut, never "-0". The web Worker writes the same text."""
    s = f"{float(a):.4f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def _v(x: object) -> str:
    return " ".join(_num(a) for a in x)  # type: ignore[attr-defined]


def check(mjcf: str, report: Report, seconds: float = 1.0) -> None:
    """Contacts deeper than 1 cm at rest, things that move on their own, and fall-through."""
    m = mujoco.MjModel.from_xml_string(mjcf)
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    names = [m.body(i).name for i in range(m.nbody)]
    for c in d.contact[: d.ncon]:
        if c.dist < -0.01:
            b1, b2 = names[m.geom_bodyid[c.geom1]], names[m.geom_bodyid[c.geom2]]
            if b1 != b2:
                report.overlaps.append(
                    {"a": b1 or "shell", "b": b2 or "shell", "depth_m": round(-float(c.dist), 3)}
                )
    bodies = [i for i, n in enumerate(names) if n.startswith("obj:") and m.body_jntnum[i]]
    start = {i: d.xpos[i].copy() for i in bodies}
    floor = float(np.min(d.geom_xpos[:, 2])) - 0.5 if m.ngeom else -1.0
    for _ in range(int(seconds / m.opt.timestep)):
        mujoco.mj_step(m, d)
    for i in bodies:
        moved = float(np.linalg.norm(d.xpos[i] - start[i]))
        report.settle_moved_m[names[i][4:]] = round(moved, 3)
        if d.xpos[i][2] < floor:
            report.fell_through.append(names[i][4:])


def _rest(manifest: dict[str, Any], report: Report, most: float = 0.03) -> None:
    """Convex parts of a scanned object sink a few mm into the floor it stands on (hull error,
    scan noise). Lift each movable object out of what supports it, so it doesn't pop up on the
    first step; deeper overlaps are left for check() to report."""
    m = mujoco.MjModel.from_xml_string(to_mjcf(manifest))
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    fixed = {_safe(o["id"]) for o in manifest["objects"] if not o["movable"]}
    lift: dict[str, float] = {}
    for c in d.contact[: d.ncon]:
        b1, b2 = (m.body(m.geom_bodyid[g]).name for g in (c.geom1, c.geom2))
        if b1 == b2 or c.dist >= 0 or abs(c.frame[2]) < 0.7:
            continue
        for mine, other in ((b1, b2), (b2, b1)):
            if mine.startswith("obj:") and (other[4:] in fixed or not other.startswith("obj:")):
                lift[mine[4:]] = max(lift.get(mine[4:], 0.0), -float(c.dist))
    for o in manifest["objects"]:
        up = lift.get(_safe(o["id"]), 0.0)
        if o["movable"] and 0 < up <= most:
            for part in o["parts"]:
                part[2::3] = [round(z + up + 0.0005, 4) for z in part[2::3]]
            report.lifted_m[o["id"]] = round(up, 4)


def build_scene(
    shell_vertices: F,
    shell_faces: Ix,
    objects: Sequence[SceneObject | dict[str, Any]] = (),
    run_check: bool = True,
) -> Bundle:
    report = Report()
    t0 = time.time()
    v, f = np.asarray(shell_vertices, np.float64), np.asarray(shell_faces, np.int64)
    f = drop_stray(v, f, report)
    shell = build_shell(v, f, report) if len(f) else []
    report.seconds["shell"] = round(time.time() - t0, 2)
    t1 = time.time()
    # Every object is listed, even one with nothing solid: the viewer makes its own parts for
    # an object the scene doesn't know.
    # One given as a dict is a finished object from an earlier scene, used as it is.
    objs = [build_object(o, report) if isinstance(o, SceneObject) else dict(o) for o in objects]
    report.seconds["objects"] = round(time.time() - t1, 2)
    manifest: dict[str, Any] = {
        "version": 1,
        "up": "z",
        "units": "m",
        "shell": shell,
        "objects": objs,
    }
    _rest(manifest, report)
    mjcf = to_mjcf(manifest)
    if run_check:
        t2 = time.time()
        check(mjcf, report)
        report.seconds["check"] = round(time.time() - t2, 2)
    report.seconds["total"] = round(time.time() - t0, 2)
    manifest["report"] = asdict(report)
    return Bundle(mjcf, manifest, report)
