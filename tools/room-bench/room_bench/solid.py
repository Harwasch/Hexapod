"""Build and test collision children in a metre, +Y-up GLB.

The open shell has no intrinsic inside. Use inward normals at exterior bounds
and the shorter exit at ambiguous interior faces. Openings, irregular
exterior boundaries and multiple storeys can be ambiguous. Shape fit is sampled, not a proof.
"""

import hashlib
import io
import math
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from time import perf_counter

import mujoco as mj
import numpy as np
import trimesh
from scipy.sparse.csgraph import connected_components
from scipy.spatial import ConvexHull

from . import _leafy, _repair, _shapes, planes, scene
from .dynamics import F, Hit, add_child, add_shell, y_up
from .model import GlbEditor, RoomError, Row, move_node, objects
from .overlaps import separation


@dataclass(frozen=True)
class Limits:
    overlap: float = 0.001
    sheet: float = 0.0008
    shape_gap: float = 0.005
    support_gap: float = 0.005
    drift: float = 0.005
    angle: float = 1.0
    reach: float = 0.020
    turn: float = 5.0
    rounds: int = 3
    seconds_per_object: float = 20
    workers: int = 3
    engine: str = "4.2.0"
    steps: int = 2500
    timestep: float = 0.002
    gravity: float = 9.81
    friction: tuple[float, ...] = (0.5, 0.005, 0.0001)
    solref: tuple[float, ...] = (0.005, 1)
    cone: int = int(mj.mjtCone.mjCONE_ELLIPTIC)
    integrator: int = int(mj.mjtIntegrator.mjINT_EULER)
    radius: float = 1e-7
    precision: int = 6  # metres, suppress sub-micron float32 roundoff at boundaries
    reasons: int = 240
    reports: int = 30
    samples: int = 24000
    pieces: int = 128
    seed: int = 1
    dense_faces: int = 24000
    horizontal: float = 0.9
    slab_ratio: float = 0.1
    advancement_steps: int = 32
    batch: int = 512
    triangle_budget: int = 250000
    wide: float = 0.15  # longest shell triangle edge that gravity leaves to the flex
    plate: float = 0.0001
    algorithm: int = 6
    leaf_cards: int = 3
    leaf_share: float = 0.2
    leaf_area: float = 0.2  # m² per blade, keep broad panels strict
    leaf_pieces: int = 8
    leaf_scale: float = 0.81
    leaf_height: float = 0.8
    leaf_bulk: float = 0.52
    leaf_warning: float = 0.03
    # At distance r the pose alone can shift a point 10 mm + r sin(0.5°).
    # LiDAR sigma is about 6 + 0.5 r² mm, higher at grazing incidence.
    # Use independent view medians, reject grazing rays and sparse patches,
    # and allow this uncertainty when vetoing evidence at a modelled plane.
    # A 4-pixel chord at ~60 px focal length spans ~17 cm at 2.5 m:
    # a 20 degree normal cone allows several sigmas of differential noise.
    # 24 points bound median range noise to a few mm at ordinary ranges.
    # Demand a majority of the footprint and three camera positions whose
    # 10 mm uncertainty balls don't intersect to avoid duplicate votes.
    # Allow grout up to 12 mm, steps within a 10 mm band and two degrees
    # of tile tilt. Check the band and tilt over the whole joined patch
    # so little local deviations cannot accumulate into stairs or a bend.
    plane_seam: float = 0.012
    plane_band: float = 0.010
    plane_tilt: float = 2.0
    # A scan can veto a move only within half the placement threshold,
    # over two thirds of the submitted footprint, even with duplicate returns.
    scan_coverage: float = 2 / 3
    plane_area: float = 0.5
    plane_range: float = 0.30
    plane_error: float = 0.05
    # A two-thirds majority lets occasional clutter dissent but keeps
    # comparable groups of views from deciding a move.
    plane_majority: float = 2 / 3
    plane_views: int = 3
    plane_points: int = 24
    plane_coverage: float = 0.6
    plane_parallel: float = 0.94
    plane_pose: float = 0.010
    plane_turn: float = 0.5


LIMITS = Limits()


@dataclass
class Result:
    data: bytes
    problems: list[Row] = field(default_factory=list)
    warnings: list[Row] = field(default_factory=list)
    leafyReasons: dict[str, str] = field(default_factory=dict)
    foliage: dict[str, dict[str, float]] = field(default_factory=dict)
    scanReasons: Row = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    fixedReasons: dict[str, str] = field(default_factory=dict)
    removed: dict[str, str] = field(default_factory=dict)
    timings: dict[str, float] = field(default_factory=dict)
    moves: dict[str, Row] = field(default_factory=dict)
    gravity: str = "skipped"
    omitted: int = 0

    @property
    def passed(self) -> bool:
        return not self.problems

    def metadata(self) -> Row:
        return {
            "fixedReasons": self.fixedReasons,
            "leafyReasons": self.leafyReasons,
            "scanReasons": self.scanReasons,
            "foliage": self.foliage,
            "removed": self.removed,
        }

    def summary(self) -> str:
        status = (
            "Passed"
            if self.passed
            else f"Refused with {len(self.problems) + self.omitted} problems"
        )
        detail = self.problems[0]["text"] if self.problems else ""
        return f"{status} for {self.counts.get('objects', 0)} objects, gravity {self.gravity}. {detail}".strip()

    def issue(
        self,
        kind: str,
        names: list[str],
        text: str,
        severity: float,
        *,
        warning: bool = False,
        **details: object,
    ) -> None:
        (self.warnings if warning else self.problems).append(
            dict(
                kind=kind,
                objects=names,
                text=" ".join(text.splitlines()).rstrip(".") + ".",
                severity=float(severity),
                **details,
            )
        )


def _reasons(result: Result, shell: str, nodes: dict[str, Row], history: set[str]) -> None:
    def valid(reason: object) -> bool:
        return isinstance(reason, str) and bool(reason.strip()) and len(reason) <= LIMITS.reasons

    for name, node in nodes.items():
        extras = node["extras"]
        if "leafy" in extras:
            if not valid(extras["leafy"]):
                result.issue(
                    "reason",
                    [name],
                    f"{name} needs a nonempty leafy reason of at most {LIMITS.reasons} characters",
                    1,
                )
            elif extras["class"].lower().replace("_", " ").replace("-", " ") not in {
                "plant",
                "plants",
                "potted plant",
                "houseplant",
                "tree",
                "trees",
                "potted tree",
                "flowers",
                "flower",
                "bouquet",
                "wreath",
                "wreaths",
                "garland",
                "garlands",
                "fern",
                "shrub",
                "vine",
                "foliage",
            }:
                result.issue(
                    "reason",
                    [name],
                    f"{name} has class {extras['class']}, extras.leafy needs a plant class",
                    1,
                )
            else:
                result.leafyReasons[name] = extras["leafy"]
        if "scanReason" in extras:
            scan = extras["scanReason"]
            if name == shell:
                ok = (
                    isinstance(scan, dict)
                    and bool(scan)
                    and all(side.strip() and valid(reason) for side, reason in scan.items())
                )
            else:
                ok = valid(scan)
            if ok:
                result.scanReasons[name] = scan
            else:
                form = "a surface to reason map" if name == shell else "a reason"
                result.issue(
                    "reason",
                    [name],
                    f"{name} needs {form} in extras.scanReason, each reason nonempty and at most {LIMITS.reasons} characters",
                    1,
                )
        if "fixedReason" in extras:
            reason = extras["fixedReason"]
            if valid(reason):
                result.fixedReasons[name] = reason
            else:
                result.issue(
                    "reason",
                    [name],
                    f"{name} needs a nonempty fixedReason of at most {LIMITS.reasons} characters",
                    1,
                )
        elif not extras["movable"] and name != shell:
            before = " and was movable in an earlier submission" if name in history else ""
            result.issue(
                "fixed",
                [name],
                f"{name} is fixed without a reason{before}, make it movable or, if it is built in or mounted, say how in extras.fixedReason",
                2 if before else 1,
            )
    removed = nodes[shell]["extras"].get("removed", {})
    if not isinstance(removed, dict):
        result.issue(
            "reason",
            [shell],
            f"{shell} needs extras.removed as a name to reason map with at most {LIMITS.reasons} characters per reason",
            1,
        )
        removed = {}
    for key, value in removed.items():
        if valid(value):
            result.removed[key] = value
        else:
            result.issue(
                "reason",
                [key],
                f"Give {key} a nonempty removal reason of at most {LIMITS.reasons} characters on {shell}",
                1,
            )
    for key in sorted(history - nodes.keys() - result.removed.keys()):
        result.issue(
            "missing",
            [key],
            f"{key} was movable and now has zero copies, restore it or explain the change in {shell} extras.removed",
            2,
        )


def _strip(nodes: list[Row]) -> None:
    for node in nodes:
        extra = node.get("extras", {})
        if "movable" not in extra:
            continue
        old = extra.pop("collision", [])
        for index in node.get("children", []):
            child = nodes[index]
            if (
                not isinstance(old, list)
                or child.get("name") not in old
                or child.get("children")
                or "movable" in child.get("extras", {})
            ):
                raise RoomError(f"{node.get('name')} must have only collision children")
            nodes[index] = {}
        node.pop("children", None)


def _gap(result: Result, name: str, gap: _shapes.Gap, transform: F, mesh: trimesh.Trimesh) -> None:
    depth, kind, local = gap
    if round(depth, LIMITS.precision) <= LIMITS.shape_gap:
        return
    point = transform[:3, :3] @ local + transform[:3, 3]
    lo, hi = mesh.bounds
    distances = np.r_[lo - point, point - hi]
    face = distances.argmax()
    side = (
        ("-x", "underside", "-z", "+x", "top", "+z")[face]
        if distances[face] >= -LIMITS.shape_gap
        else "inside"
    )
    error = "collision protrudes" if kind == "excess" else "visible surface lacks collision by"
    result.issue(
        "fit",
        [name],
        f"{name} {error} {depth * 1000:.3f} mm on the {side} near {point.round(4).tolist()} m, split into closed parts to stay within {LIMITS.shape_gap * 1000:g} mm",
        depth / LIMITS.shape_gap,
        mm=depth * 1000,
        side=side,
        where=point.tolist(),
        error=kind,
    )


def _room(
    result: Result,
    cache: Path,
    history: set[str],
    embedded: bool,
    fallback: bool,
    depth: planes.Depth | None,
) -> tuple[trimesh.Trimesh, str, dict[str, Row], dict[str, list[trimesh.Trimesh]]]:
    edit = GlbEditor(result.data)
    raw = edit.doc["nodes"]
    if not embedded:
        _strip(raw)
    # Read the original chunk even if a non-finite vertex has contaminated
    # its JSON accessor bounds. The strict writer would obscure the owner.
    named = {n["name"]: n for n in raw if "mesh" in n}
    graph = trimesh.load_scene(
        io.BytesIO(result.data),
        file_type="glb",
        process=False,
        skip_materials=True,
        merge_primitives=True,
    )
    meshes = {
        n: graph.geometry[graph.graph[n][1]] for n in graph.graph.nodes_geometry if n in named
    }
    try:
        rows = objects(edit.doc, meshes, draft=not embedded)
    except RoomError as exc:
        raise RoomError(
            f"{exc}, give every object extras class, material, massKg, massSource (estimated or measured) and movable, and exactly one fixed object class shell"
        ) from None
    shell = next(r["name"] for r in rows if r["class"] == "shell")
    nodes = {r["name"]: named[r["name"]] for r in rows}
    _reasons(result, shell, nodes, history)
    walls = meshes[shell].copy().apply_transform(graph.graph[shell][0])
    if not np.isfinite(walls.vertices).all() or not walls.area > 0:
        raise RoomError(f"{shell} needs at least one finite triangle")
    if depth is not None:
        world = {
            n: meshes[n].copy().apply_transform(graph.graph[n][0]) for n in nodes if n != shell
        }
        planes.compare(
            result,
            depth,
            {shell: walls, **world},
            {n: v["extras"] for n, v in nodes.items()},
            shell,
            LIMITS,
            {n: planes.materials(edit.doc, node, n == shell) for n, node in nodes.items()},
        )
        del world
    nodes.pop(shell)["extras"]["collision"] = "static"
    movable = sum(n["extras"]["movable"] for n in nodes.values())
    result.counts = {"objects": len(nodes), "movable": movable, "fixed": len(nodes) - movable}
    solids: dict[str, list[trimesh.Trimesh]] = {}
    if not embedded:
        cache.mkdir(exist_ok=True, parents=True)
        if result.leafyReasons:
            (cache / "leafy").mkdir(exist_ok=True)

    cards: dict[str, trimesh.Trimesh] = {}
    building: dict[tuple[int, bytes], Lock] = {}

    def make(name: str) -> tuple[list[trimesh.Trimesh], _shapes.Gap]:
        pose = graph.graph[name][0]
        linear = pose[:3, :3]
        scale = np.linalg.cholesky((linear.T @ linear).round(12)).T
        scale[scale == 0] = 0
        # linear = orthogonal (possibly mirrored) @ scale.
        down = np.linalg.solve(scale.T, -linear[1])
        mesh = meshes[name]
        leaves = None
        if name in result.leafyReasons:
            mesh, leaves = _leafy.split(mesh, scale, down, LIMITS)
        if not embedded:
            # Coalesce concurrent copies. Otherwise two workers can publish
            # different float32 origins for the very same translated solid.
            parts: list[trimesh.Trimesh] = []
            gap: _shapes.Gap = (0.0, "", np.zeros(3))
            if mesh is not None:
                bucket = (
                    len(mesh.faces),
                    np.ptp(mesh.vertices, axis=0).round(LIMITS.precision - 1).tobytes(),
                )
                with building.setdefault(bucket, Lock()):
                    # Only strict parts use the disk cache. Recompute the crown
                    # and coverage from the submitted leaves on every check.
                    parts, gap = _shapes.build(
                        mesh, cache / "leafy" if leaves is not None else cache, scale, LIMITS, down
                    )
            if leaves is not None:
                crowns, result.foliage[name] = _leafy.crowns(leaves, scale, down, LIMITS, None)
                if len(parts) + len(crowns) > LIMITS.pieces:
                    raise _repair.ShapeError("too many collision parts, simplify the plant base")
                parts.extend(crowns)
                cards[name] = leaves.apply_transform(pose)
            return parts, gap
        children = nodes[name]["extras"]["collision"]
        if not isinstance(children, list) or not children:
            raise _repair.ShapeError("zero convex children, rebuild collision")
        if len(children) > LIMITS.pieces:
            raise _repair.ShapeError(
                f"{len(children)} collision children, rebuild with at most {LIMITS.pieces}"
            )
        parts = []
        for key in children:
            local = graph.graph.get(frame_to=key, frame_from=name)[0]
            part = meshes[key].copy().apply_transform(local)
            if not part.is_volume or not part.is_convex:
                raise _repair.ShapeError(
                    f"invalid {len(part.faces)}-face child {key}, rebuild collision"
                )
            parts.append(part)
        strict = parts
        if leaves is not None:
            crowns, result.foliage[name] = _leafy.crowns(leaves, scale, down, LIMITS, parts)
            strict = parts[: -len(crowns)]
            if bool(strict) != (mesh is not None):
                raise _repair.ShapeError("wrong number of plant base collision children")
            cards[name] = leaves.apply_transform(pose)
        if mesh is None:
            return parts, (0.0, "", np.zeros(3))
        visible = _repair.validate(mesh, LIMITS, scale, down)
        return parts, _shapes.measured(visible, strict, scale, LIMITS)

    with ThreadPoolExecutor(max_workers=LIMITS.workers) as pool:
        jobs = {n: pool.submit(make, n) for n in nodes}
        for name, node in nodes.items():
            try:
                parts, gap = jobs[name].result()
            except Exception as exc:  # noqa: BLE001 - isolate failures to the submitted object
                reason = (
                    str(exc)
                    if isinstance(exc, _repair.ShapeError)
                    else "could not close the surface, split it into simpler parts"
                )
                result.issue("solid", [name], f"{name} can't be turned into a solid: {reason}", 1e6)
                if not fallback:
                    continue
                mesh = meshes[name]
                try:
                    hull = mesh.convex_hull
                except (ValueError, RuntimeError):
                    hull = trimesh.creation.box(extents=np.maximum(mesh.extents, LIMITS.overlap))
                    hull.apply_translation(mesh.bounds.mean(0))
                parts, gap = [hull], (0.0, "", np.zeros(3))
            pose = graph.graph[name][0]
            if not embedded:
                node["children"] = []
                node["extras"]["collision"] = []
                for j, part in enumerate(parts):
                    key = f"{name}.convex.{j}"
                    while key in named:
                        key += "_"
                    shift = part.metadata.get("cache_shift")
                    local = part if shift is None else part.copy().apply_translation(-shift)
                    named[key] = add_child(edit, node, key, local)
                    if shift is not None:
                        named[key]["translation"] = shift.tolist()
            if gap[0]:
                _gap(result, name, gap, pose, meshes[name].copy().apply_transform(pose))
            solids[name] = [part.apply_transform(pose) for part in parts]
    if not embedded and all(np.isfinite(meshes[n].vertices).all() for n in nodes):
        result.data = edit.encode()
    for name in nodes:
        if name in cards and name in solids and not fallback:
            for other, amount in _leafy.penetrations(
                cards[name], walls, shell, solids, name, LIMITS
            ).items():
                if round(amount, LIMITS.precision) > LIMITS.leaf_warning:
                    result.issue(
                        "leaves",
                        [name, other],
                        f"{name} leaves extend {amount * 1000:.2f} mm into {other}",
                        amount / LIMITS.leaf_warning,
                        warning=True,
                        mm=amount * 1000,
                    )
    return walls, shell, nodes, solids


@dataclass
class Contacts:
    hits: list[Hit] = field(default_factory=list)
    below: dict[str, tuple[float, str]] = field(default_factory=dict)
    near: dict[str, set[str]] = field(default_factory=dict)

    def support(self, name: str, other: str, gap: float) -> None:
        if (
            round(gap, LIMITS.precision) >= -LIMITS.overlap
            and gap < self.below.get(name, (math.inf, ""))[0]
        ):
            self.below[name] = (max(0.0, float(gap)), other)

    def contact(self, a: str, b: str, depth: float, normal: F) -> None:
        if round(depth, LIMITS.precision) >= -LIMITS.support_gap:
            self.near.setdefault(a, set()).add(b)
            self.near.setdefault(b, set()).add(a)
        if depth > LIMITS.radius:
            self.hits.append(Hit(a, b, float(depth), normal))


Patches = tuple[list[F], trimesh.Trimesh | None]


def _box_intervals(tris: F, lo: F, hi: F) -> tuple[F, F, F]:
    """SAT for a batch of finite triangles against an axis-aligned box.
    Each separating plane also bounds the possible vertical translations.
    """
    edges = np.roll(tris, 1, axis=1) - tris
    axes = np.concatenate(
        (
            np.broadcast_to(np.eye(3), tris.shape),
            np.cross(edges[:, 0], edges[:, 1])[:, None],
            np.cross(edges[:, :, None], np.eye(3)).reshape(len(tris), 9, 3),
        ),
        axis=1,
    )
    lengths = np.linalg.norm(axes, axis=2)
    axes /= np.where(lengths > 0, lengths, 1)[:, :, None]
    extent = abs(axes) @ ((hi - lo) * 0.5)
    projection = axes @ (tris - (lo + hi) * 0.5).transpose(0, 2, 1)
    bottom = projection.min(2) - extent
    top = projection.max(2) + extent
    # A cross axis supports a facet only on the side containing
    # its generating triangle edge, not the opposite vertex alone.
    edge_id = np.repeat(np.arange(3), 3)
    edge_plane = projection[:, np.arange(4, 13), edge_id]
    opposite = projection[:, np.arange(4, 13), (edge_id + 1) % 3]
    bottom[:, 4:][opposite < edge_plane] = -np.inf
    top[:, 4:][opposite > edge_plane] = np.inf
    offset = np.maximum(bottom, -top)
    separation = np.where(lengths > 0, offset, -np.inf).max(1)
    slope = axes[:, :, 1]
    flat = abs(slope) < 1e-10
    divisor = np.where(flat, 1, slope)
    down = np.where(flat, -np.inf, np.where(slope > 0, bottom, top) / divisor).max(1)
    up = np.where(flat, np.inf, np.where(slope > 0, top, bottom) / divisor).min(1)
    down[(flat & (offset > LIMITS.radius)).any(1)] = np.inf
    return separation, down, up


def _shell(
    contacts: Contacts,
    shell: str,
    walls: trimesh.Trimesh,
    patches: Patches,
    solids: dict[str, list[trimesh.Trimesh]],
) -> None:
    """Intersect vertical lines with triangle minus convex part in translation space.

    A zero in that interval means the actual finite triangle intersects.
    Measure penetration along the inward normal, even past the midpoint.
    """
    rectangles, remaining = patches
    triangles = remaining.triangles if remaining is not None else np.empty((0, 3, 3))
    corners = []
    normals = []
    for low, high in rectangles:
        axis = np.flatnonzero(low != high)[0]
        edge = np.eye(3)[axis] * (high - low)[axis]
        corners.append(np.stack([low, low + edge, high, high - edge]))
        normals.append((low == high).astype(float))
    low = np.vstack([triangles.min(1), *(r[0] for r in rectangles)])
    high = np.vstack([triangles.max(1), *(r[1] for r in rectangles)])
    outer = walls.bounds
    slab = walls.extents[1] < LIMITS.slab_ratio * min(walls.extents[0], walls.extents[2])

    # Keep coordinate sweeps contiguous for dense scans.
    lx, ly, lz = low.T.copy()
    hx, hy, hz = high.T.copy()
    for name, parts in solids.items():
        for part in sorted(parts, key=lambda p: p.bounds[0, 1]):
            lo, hi = part.bounds
            window = LIMITS.support_gap
            # A piece wholly past an exterior wall no longer intersects
            # the wall in 3D. Check the finite projected face for openings.
            if not slab:
                for wall_axis in (0, 2):
                    if (
                        hi[wall_axis] >= outer[0, wall_axis]
                        and lo[wall_axis] <= outer[1, wall_axis]
                    ):
                        continue
                    side = int(lo[wall_axis] > outer[1, wall_axis])
                    plane = outer[side, wall_axis]
                    faces = (low[:, wall_axis] == plane) & (high[:, wall_axis] == plane)
                    other = np.arange(3) != wall_axis
                    for i in np.flatnonzero(faces):
                        tri = triangles[i] if i < len(triangles) else corners[i - len(triangles)]
                        projection = (tri[:, None, other] - part.vertices[:, other]).reshape(-1, 2)
                        if ConvexHull(projection).equations[:, 2].max() <= LIMITS.radius:
                            depth = hi[wall_axis] - plane if side else plane - lo[wall_axis]
                            contacts.contact(
                                shell, name, depth, np.eye(3)[wall_axis] * (1 - 2 * side)
                            )
                            break
            use = (
                (hx >= lo[0] - window)
                & (lx <= hi[0] + window)
                & (hz >= lo[2] - window)
                & (lz <= hi[2] + window)
                & (hy >= lo[1] - max(window, contacts.below.get(name, (math.inf, ""))[0]))
                & ((ly <= hi[1] + window) | (ly <= outer[int(slab), 1] + window))
            )
            lowest = math.inf
            beyond = 0.0
            deepest: dict[tuple[float, ...], tuple[float, F]] = {}
            indices = np.flatnonzero(use)
            ids = indices[indices < len(triangles)]
            vertices = part.vertices
            batch = None
            if len(vertices) > 20 and len(ids):
                flo = part.triangles.min(1).T.copy()
                fhi = part.triangles.max(1).T.copy()
            if len(ids) > 1 and len(vertices) == 8 and ((vertices == lo) | (vertices == hi)).all():
                batch = _box_intervals(triangles[ids], lo, hi)
            for k, i in enumerate(indices):
                if i < len(triangles):
                    assert remaining is not None
                    tri = triangles[i]
                    n = remaining.face_normals[i].copy()
                else:
                    tri = corners[i - len(triangles)]
                    n = normals[i - len(triangles)].copy()
                if not n.any():
                    continue
                axis = abs(n).argmax()
                # An interior sheet may be approached from either side,
                # regardless of winding, height, or position in the room.
                sides = outer[:, axis] - tri[:, axis].mean()
                ambiguous = False
                if slab and axis == 1:
                    n *= np.sign(n[1])
                elif min(abs(sides)) <= window and np.ptp(sides) > 2 * window:
                    n *= np.sign(n[axis] * sides.sum())
                else:
                    ambiguous = True
                    proj = (vertices - tri[0]) @ n
                    if proj.min() + proj.max() < 0:
                        n = -n
                if batch is not None and i < len(triangles) and not ambiguous:
                    separation, down, up = (column[k] for column in batch)
                else:
                    local: F = vertices
                    if len(vertices) > 20 and i < len(triangles):
                        # Both ends of any vertical contact interval lie
                        # on faces meeting this footprint. Retain the full
                        # faces, plus a support margin for near contacts.
                        fx, _, fz = flo
                        gx, _, gz = fhi
                        mask = (
                            (fx <= hx[i] + window)
                            & (gx >= lx[i] - window)
                            & (fz <= hz[i] + window)
                            & (gz >= lz[i] - window)
                        )
                        if not mask.any():
                            continue
                        ids = np.unique(part.faces[mask])
                        local = vertices[ids]
                        # A single face may be coplanar with the triangle.
                        local = np.vstack(
                            [local, vertices[vertices.argmin(0)], vertices[vertices.argmax(0)]]
                        )
                    eq = ConvexHull((tri[:, None, :] - local).reshape(-1, 3)).equations
                    offsets = eq[:, 3]
                    separation = offsets.max()
                    slope = eq[:, 1]
                    flat = abs(slope) < 1e-10
                    along = -offsets[~flat] / slope[~flat]
                    down = along[slope[~flat] < 0].max()
                    up = along[slope[~flat] > 0].min()
                    if (offsets[flat] > LIMITS.radius).any():
                        down = np.inf
                if down <= up + LIMITS.radius:
                    contacts.support(name, shell, -up)
                    if (
                        abs(n[1]) > LIMITS.horizontal
                        and (up < lowest or slab)
                        and (slab or abs(sides[0]) <= window)
                    ):
                        lowest = up
                        beyond = max(beyond if slab else 0.0, up if down > 0 and n[1] > 0 else 0.0)
                if separation > window:
                    continue
                depth = float(((tri[0] - vertices) @ n).max())
                # Overhanging a board can put the adjacent side plane
                # deep inside an object that merely touches its finite rim.
                if ambiguous and -separation + LIMITS.radius < depth:
                    n = eq[offsets.argmax(), :3]
                    depth = -separation
                contacts.near.setdefault(name, set()).add(shell)
                if separation > LIMITS.radius or depth <= LIMITS.radius:
                    continue
                key = tuple(n.round(LIMITS.precision))
                if key not in deepest or deepest[key][0] < depth:
                    deepest[key] = (depth, n)
            if beyond:
                contacts.contact(shell, name, beyond, np.array([0.0, 1.0, 0.0]))
            for depth, n in deepest.values():
                contacts.contact(shell, name, depth, n)


def _spec(solids: dict[str, list[trimesh.Trimesh]], nodes: dict[str, Row]) -> mj.MjSpec:
    spec = mj.MjSpec()
    spec.compiler.usethread = False
    spec.option.timestep = LIMITS.timestep
    spec.option.gravity = [0, 0, -LIMITS.gravity]
    spec.option.cone = LIMITS.cone
    spec.option.integrator = LIMITS.integrator
    for i, (name, parts) in enumerate(solids.items()):
        extra = nodes[name]["extras"]
        origin = np.vstack([p.bounds for p in parts]).mean(0)
        body = spec.worldbody.add_body(name=f"obj:{i}", pos=scene.from_y_up(origin[None])[0])
        if extra["movable"]:
            body.add_freejoint()
        volume = sum(p.volume for p in parts)
        for j, p in enumerate(parts):
            key = f"{i}_{j}"
            spec.add_mesh(name=key, uservert=scene.from_y_up(p.vertices - origin).ravel())
            body.add_geom(
                type=mj.mjtGeom.mjGEOM_MESH,
                meshname=key,
                mass=extra["massKg"] * p.volume / volume,
                friction=LIMITS.friction,
                solref=LIMITS.solref,
            )
    return spec


def _pairs(
    contacts: Contacts, m: mj.MjModel, d: mj.MjData, solids: dict[str, list[trimesh.Trimesh]]
) -> None:
    """Use convex witnesses for fixed and free pairs alike. Advance vertically
    to the separating plane for the support distance, without integrating."""
    names = [name for name, parts in solids.items() for _ in parts]
    bounds = np.array([p.bounds for parts in solids.values() for p in parts])
    witness = np.zeros(6)
    body = m.geom_bodyid
    for i, (lo, hi) in enumerate(bounds):
        distances = np.maximum(lo - bounds[:i, 1], bounds[:i, 0] - hi)
        nearby = np.maximum(distances[:, 0], distances[:, 2]) <= LIMITS.support_gap
        for j in np.flatnonzero(nearby & (body[:i] != body[i])):
            a, b = names[j], names[i]
            gaps = distances[j]
            initial = d.geom_xpos[i, 2]
            distance = mj.mj_geomDistance(m, d, j, i, np.inf, witness)
            if not math.isfinite(distance):
                distance = 0.0
            delta = y_up(witness[3:] - witness[:3])
            if abs(distance) > LIMITS.radius:
                normal = delta / distance
                if not np.isclose(np.linalg.norm(normal), 1):
                    # EPA can return coincident witnesses for nested solids.
                    # Keep its measured penetration and choose the shortest
                    # escape along a bounds axis. Tiny distances are contact.
                    if abs(distance) <= 10**-LIMITS.precision:
                        distance = 0.0
                    axis = gaps.argmax()
                    normal = np.eye(3)[axis]
                    if lo[axis] + hi[axis] < bounds[j, :, axis].sum():
                        normal = -normal
            else:
                normal = np.zeros(3)
            contacts.contact(a, b, -distance, normal)
            if max(gaps[0], gaps[2]) > LIMITS.radius or distance < -LIMITS.overlap:
                continue
            sign = 1 if lo[1] + hi[1] >= bounds[j, :, 1].sum() else -1
            travel = 0.0
            for _ in range(LIMITS.advancement_steps):
                if distance <= LIMITS.radius:
                    top, bottom = (b, a) if sign > 0 else (a, b)
                    contacts.support(top, bottom, travel)
                    break
                up = sign * (witness[5] - witness[2]) / distance
                if not math.isfinite(up) or up <= LIMITS.radius:
                    break
                travel += distance / up
                d.geom_xpos[i, 2] = initial - sign * travel
                distance = mj.mj_geomDistance(m, d, j, i, np.inf, witness)
            d.geom_xpos[i, 2] = initial


def _direction(delta: F) -> Row:
    length = float(np.linalg.norm(delta))
    unit = delta / length if length else delta
    words = []
    for axis, value, pair in zip(
        "XYZ", unit, (("left", "right"), ("down", "up"), ("back", "forward")), strict=True
    ):
        if round(abs(value), 3):
            words.append(f"{pair[int(value > 0)]} ({'+' if value > 0 else '-'}{axis})")
    return {
        "mm": length * 1000,
        "direction": " and ".join(words) or "no translation",
        "vectorMm": (delta * 1000).tolist(),
    }


def _overlaps(result: Result, contacts: Contacts, movable: set[str]) -> None:
    groups: dict[tuple[str, str], list[Hit]] = {}
    for hit in contacts.hits:
        groups.setdefault((hit.a, hit.b), []).append(hit)
    for (a, b), hits in groups.items():
        deepest = max(hits, key=lambda h: h.depth)
        if round(deepest.depth, LIMITS.precision) <= LIMITS.overlap:
            continue
        first = a in movable and b not in movable
        name = a if first else b
        try:
            delta = separation(np.stack([h.normal for h in hits]), hits)
            move = _direction(-delta if first else delta)
            advice = f"move {name} {move['mm']:.3f} mm {move['direction']}"
        except ValueError:
            move = _direction(deepest.normal * deepest.depth * (-1 if first else 1))
            advice = f"free {name} from opposing contacts, starting {move['mm']:.3f} mm {move['direction']} at the deepest one"
        result.issue(
            "overlap",
            [a, b],
            f"{a} and {b} overlap by {deepest.depth * 1000:.3f} mm (limit {LIMITS.overlap * 1000:g} mm), {advice}",
            deepest.depth / LIMITS.overlap,
            depthMm=deepest.depth * 1000,
            move=name,
            **move,
        )


def _support(result: Result, contacts: Contacts, movable: set[str], names: Iterable[str]) -> None:
    for name in names:
        gap, other = contacts.below.get(name, (math.inf, ""))
        if name not in movable:
            continue
        if round(gap, LIMITS.precision) > LIMITS.support_gap and not contacts.near.get(name):
            if other:
                result.issue(
                    "floating",
                    [name, other],
                    f"{name} floats {gap * 1000:.3f} mm above {other}, lower it along -Y to within {LIMITS.support_gap * 1000:g} mm",
                    gap / LIMITS.support_gap,
                    **_direction(np.array([0.0, -gap, 0.0])),
                )
            else:
                result.issue(
                    "floating",
                    [name],
                    f"{name} has zero surfaces below it, place it within {LIMITS.support_gap * 1000:g} mm of a support",
                    1e3,
                    mm=None,
                )


def _rectangles(walls: trimesh.Trimesh) -> Patches:
    """Recognize planar rectangular facets by a closed rectangular boundary.
    A single contact face avoids artificial ridges at internal triangle seams."""
    rectangles = []
    used = np.zeros(len(walls.faces), bool)
    for group in walls.facets:
        faces = walls.faces[group]
        points = walls.vertices[faces.ravel()]
        lo, hi = points.min(0), points.max(0)
        flat = lo == hi
        if flat.sum() != 1:
            continue
        area = np.prod((hi - lo)[~flat])
        if not math.isclose(float(walls.area_faces[group].sum()), area, rel_tol=1e-10):
            continue
        edges = walls.edges_unique_inverse.reshape(-1, 3)[group]
        ids, counts = np.unique(edges, return_counts=True)
        rim = walls.vertices[walls.edges_unique[ids[counts == 1]]].mean(1)
        if not len(rim) or not np.all(((rim == lo) | (rim == hi))[:, ~flat].any(1)):
            continue
        rectangles.append(np.array([lo, hi]))
        used[group] = True
    if not used.any():
        return rectangles, walls
    if used.all():
        return rectangles, None
    remaining = walls.submesh([~used], append=True, repair=False)
    assert isinstance(remaining, trimesh.Trimesh)
    return rectangles, remaining


def _trials(
    result: Result,
    spec: mj.MjSpec,
    patches: Patches,
    solids: dict[str, list[trimesh.Trimesh]],
    movable: set[str],
    contacts: Contacts,
    nodes: dict[str, Row],
    cache: Path,
) -> None:
    # On dense scans, isolate groups whose swept bounds cannot meet.
    # Only a complete, successful, in-bounds trajectory is reusable.
    rectangles, remaining = patches
    if remaining is not None and len(remaining.faces) > LIMITS.dense_faces and len(movable) > 1:
        boxes = np.array(
            [
                [np.min([p.bounds[0] for p in parts], 0), np.max([p.bounds[1] for p in parts], 0)]
                for parts in solids.values()
            ]
        )
        gap = boxes[:, None, 0] - boxes[None, :, 1]
        count, labels = connected_components(
            (gap.max(2) <= 2 * LIMITS.reach) & (gap.max(2).T <= 2 * LIMITS.reach), directed=False
        )
        groups: list[dict[str, list[trimesh.Trimesh]]] = [{} for _ in range(count)]
        for i, name in zip(labels, solids, strict=True):
            groups[i][name] = solids[name]
        # One support shared by two objects keeps them in the same trial.
        key = hashlib.sha256(repr(LIMITS).encode())
        key.update(np.asarray(rectangles).tobytes())
        key.update(remaining.vertices.tobytes())
        key.update(remaining.faces.tobytes())
        for group in groups:
            active = movable.intersection(group)
            if not active:
                continue
            digest = key.copy()
            for n, parts in group.items():
                digest.update(
                    repr((n, n in active, nodes[n]["extras"]["massKg"], len(parts))).encode()
                )
                for p in parts:
                    digest.update(repr((len(p.vertices), len(p.faces))).encode())
                    digest.update(p.vertices.tobytes())
                    digest.update(p.faces.tobytes())
            path = cache / ("gravity-" + digest.hexdigest())
            if path.is_file() and path.read_bytes() == digest.digest():
                continue
            trial = Result(b"")
            _gravity(trial, _spec(group, nodes), patches, group, active, contacts, isolated=True)
            if trial.gravity != "passed":
                break
            cache.mkdir(exist_ok=True, parents=True)
            path.write_bytes(digest.digest())
        else:
            result.gravity = "passed"
            return
    _gravity(result, spec, patches, solids, movable, contacts)


def _add_walls(spec: mj.MjSpec, patch: trimesh.Trimesh) -> None:
    """Resting contacts on a flex creep sideways where its triangles are larger
    than the objects. Give those triangles a thin plate each, behind the face."""
    edges = patch.edges_unique_length[patch.edges_unique_inverse].reshape(-1, 3)
    longest = edges.max(1)
    # Leave slivers narrower than a plate is thick to the flex.
    wide = (longest > LIMITS.wide) & (patch.area_faces > longest * LIMITS.plate)
    for i in np.flatnonzero(wide):
        face = patch.triangles[i]
        key = f"wall:{i}"
        spec.add_mesh(
            name=key,
            uservert=scene.from_y_up(
                np.vstack([face, face - LIMITS.plate * patch.face_normals[i]])
            ).ravel(),
        )
        spec.worldbody.add_geom(
            type=mj.mjtGeom.mjGEOM_MESH,
            meshname=key,
            friction=LIMITS.friction,
            solref=LIMITS.solref,
        )
    if not wide.all():
        fine = patch if not wide.any() else patch.submesh([~wide], append=True, repair=False)
        assert isinstance(fine, trimesh.Trimesh)
        add_shell(spec, fine, LIMITS.radius, LIMITS.solref, LIMITS.friction)


def _gravity(
    result: Result,
    spec: mj.MjSpec,
    patches: Patches,
    solids: dict[str, list[trimesh.Trimesh]],
    movable: set[str],
    contacts: Contacts,
    isolated: bool = False,
    ends: dict[str, tuple[F, F]] | None = None,
) -> None:
    ids = [i + 1 for i, name in enumerate(solids) if name in movable]
    names = [name for name in solids if name in movable]
    if not ids:
        result.gravity = "no movable objects"
        return
    # Keep all triangles reachable inside a translation + rotation bound.
    # If any body leaves it, discard the entire trajectory and replay.
    rectangles, remainder = patches
    for rect in rectangles:
        low, high = scene.from_y_up(rect)
        spec.worldbody.add_geom(
            type=mj.mjtGeom.mjGEOM_BOX,
            pos=(low + high) / 2,
            size=np.maximum(abs(high - low) / 2, LIMITS.radius),
            friction=LIMITS.friction,
            solref=LIMITS.solref,
        )
    triangles = remainder.triangles if remainder is not None else np.empty((0, 3, 3))
    lo, hi = triangles.min(1), triangles.max(1)
    use = np.zeros(len(lo), bool)
    bounds = [np.vstack([p.bounds for p in solids[n]]) for n in names]
    for box in bounds:
        use |= ((hi >= box.min(0) - LIMITS.reach) & (lo <= box.max(0) + LIMITS.reach)).all(1)
    radii = np.array([np.linalg.norm(np.ptp(box, axis=0)) for box in bounds])
    result.gravity = "failed"
    for full in (False, True):
        trial = spec.copy()
        if full or use.all():
            patch = remainder
        elif use.any():
            assert remainder is not None
            partial = remainder.submesh([use], append=True, repair=False)
            assert isinstance(partial, trimesh.Trimesh)
            patch = partial
        else:
            patch = None
        if patch is not None:
            _add_walls(trial, patch)
        m = trial.compile()
        d = mj.MjData(m)
        mj.mj_forward(m, d)
        start = d.xipos[ids].copy()
        initial = d.qpos.reshape(-1, 7).copy()
        for step in range(LIMITS.steps):
            mj.mj_step(m, d)
            q = d.qpos.reshape(-1, 7)
            if (
                any(w.number for w in d.warning)
                or not np.isfinite(d.qpos).all()
                or not np.isfinite(d.qvel).all()
                or not math.isclose(d.time, (step + 1) * LIMITS.timestep, abs_tol=LIMITS.radius)
            ):
                warnings = [mj.mjtWarning(i).name for i, w in enumerate(d.warning) if w.number]
                result.issue(
                    "unstable",
                    names,
                    f"Unstable gravity at step {step + 1} ({', '.join(warnings) or 'invalid state'}) near {', '.join(names)}, check masses and thin contacts",
                    1e6,
                    step=step + 1,
                )
                return
            if isolated or (not full and not use.all()):
                travel = np.linalg.norm(
                    q[:, :3] - initial[:, :3], axis=1
                ) + 2 * radii * np.linalg.norm(q[:, 4:], axis=1)
                if np.any(travel + LIMITS.radius >= LIMITS.reach):
                    if isolated:
                        return
                    break
        else:
            break
    mj.mj_forward(m, d)
    if any(w.number for w in d.warning) or not np.isfinite(d.xipos[ids]).all():
        result.issue(
            "unstable",
            names,
            f"Invalid end state at step {LIMITS.steps} near {', '.join(names)}, check mass and contact geometry",
            1e6,
        )
        return
    result.gravity = "passed"
    for i, name in enumerate(names):
        delta = y_up(d.xipos[ids[i]] - start[i])
        quat = q[i, 3:]
        angle = math.degrees(2 * math.atan2(np.linalg.norm(quat[1:]), abs(quat[0])))
        move = _direction(delta)
        if round(move["mm"] / 1000, LIMITS.precision) <= LIMITS.drift and angle <= LIMITS.angle:
            continue
        if ends is not None:
            velocity = d.qvel.reshape(-1, 6)[i]
            if (
                np.linalg.norm(velocity[:3]) <= LIMITS.drift
                and math.degrees(np.linalg.norm(velocity[3:])) <= LIMITS.angle
            ):
                basis = y_up(np.eye(3))
                rotation = basis.T @ d.xmat[ids[i]].reshape(3, 3) @ basis
                ends[name] = (delta, rotation)
        result.gravity = "failed"
        near = sorted(contacts.near.get(name, ()))
        cause = f" at contact with {near[0]}" if len(near) == 1 else ""
        gap, other = contacts.below.get(name, (math.inf, ""))
        if other and gap > LIMITS.support_gap:
            cause += f" after starting {gap * 1000:.3f} mm above {other}"
        result.issue(
            "moved",
            [name],
            f"After {LIMITS.steps * LIMITS.timestep:g} s {name} moved {move['mm']:.3f} mm {move['direction']} and rotated {angle:.3f} degrees{cause}, balance it on its support to stay within {LIMITS.drift * 1000:g} mm and {LIMITS.angle:g} degrees",
            max(move["mm"] / (LIMITS.drift * 1000), angle / LIMITS.angle),
            degrees=angle,
            neighbours=near,
            **move,
        )


def _settle(
    result: Result,
    contacts: Contacts,
    movable: set[str],
    cache: Path,
    history: set[str],
    centres: dict[str, F],
    depth: planes.Depth | None,
) -> Result:
    changes: dict[str, F] = {}
    supports: dict[str, str] = {}
    blocked = {
        n
        for p in result.problems
        if p["kind"] in ("solid", "fit", "misplaced")
        for n in p["objects"]
    }
    for h in contacts.hits:
        if round(h.depth, LIMITS.precision) > LIMITS.reach:
            blocked.update((h.a, h.b))
            continue
        first = h.a in movable and (h.b not in movable or h.normal[1] < 0)
        name = h.a if first else h.b
        if name in movable:
            normal = -h.normal if first else h.normal
            if normal[1] > LIMITS.horizontal:
                supports[name] = h.b if first else h.a
            delta = changes.setdefault(name, np.zeros(3))
            delta += normal * max(0, h.depth - delta @ normal)

    # Propagate support motion even through zero gaps. Bound the net
    # translation from the submitted pose, including inherited motion.
    visited: set[str] = set()

    def place(name: str) -> F:
        if name not in movable or name in blocked:
            changes.pop(name, None)
            return np.zeros(3)
        if name not in visited:
            visited.add(name)
            delta = changes.get(name, np.zeros(3))
            if name in supports:
                delta = delta + place(supports[name])
            elif name in contacts.below:
                gap, base = contacts.below[name]
                carry = place(base).copy()
                carry[1] -= gap
                if gap <= LIMITS.reach + LIMITS.radius and not delta[1]:
                    delta = delta + carry
            length = float(np.linalg.norm(delta))
            if LIMITS.radius < length <= LIMITS.reach + LIMITS.radius:
                changes[name] = delta * min(1.0, LIMITS.reach / length)
            else:
                changes.pop(name, None)
        return changes.get(name, np.zeros(3))

    for name in sorted(movable):
        place(name)
    # Track net centre-of-mass displacement and rotation from the submission.
    # Reapply each trial to the original bytes so a rejected move rolls back fully.
    poses = {n: (t, np.eye(3)) for n, t in changes.items()}
    embedded = not any(p["kind"] == "solid" for p in result.problems)
    for attempt in range(LIMITS.rounds + 1):
        data = result.data
        moves = {}
        for name, (delta, rotation) in poses.items():
            pose = np.eye(4)
            pose[:3, :3] = rotation
            pose[:3, 3] = delta
            if name in centres:
                pose[:3, 3] += centres[name] - rotation @ centres[name]
            data = move_node(data, name, pose)
            moves[name] = dict(_direction(delta), degrees=_angle(rotation))
        ends: dict[str, tuple[F, F]] = {}
        after = check(
            data,
            cache,
            history=history,
            embedded=embedded,
            depth=depth,
            _ends=ends,
            all_problems=True,
        )
        failed: set[str] = set()
        for problem in after.problems:
            if problem["kind"] == "invalid":
                return result
            if problem["kind"] in {"floating", "moved"}:
                failed.add(problem["objects"][0])
            elif problem["kind"] in {"overlap", "unstable"}:
                failed.update(problem["objects"])
        retry = False
        for name in failed:
            if name not in blocked and name in ends and attempt < LIMITS.rounds - 1:
                shift, turn = ends[name]
                old, previous = poses.get(name, (np.zeros(3), np.eye(3)))
                delta = old + shift
                rotation = turn @ previous
                if np.linalg.norm(delta) <= LIMITS.reach and _angle(rotation) <= LIMITS.turn:
                    poses[name] = delta, rotation
                    retry = True
                    continue
            if poses.pop(name, None) is not None:
                retry = True
        if not retry:
            after.moves = moves
            return after
    return result


def _angle(rotation: F) -> float:
    return math.degrees(math.acos(np.clip((np.trace(rotation) - 1) / 2, -1, 1)))


def check(
    data: bytes,
    cache: Path,
    *,
    history: Iterable[str] | None = None,
    depth: planes.Depth | None = None,
    settle: bool = False,
    embedded: bool = False,
    whole: bool = False,
    fallback: bool = False,
    all_problems: bool = False,
    _ends: dict[str, tuple[F, F]] | None = None,
) -> Result:
    """Check submitted poses, or recheck existing collision children with embedded=True.

    whole reloads the generated bytes and always simulates all bodies together.
    History contains names previously submitted as movable. Counts exclude
    the shell. A shape construction failure leaves that node in draft form.
    """
    started = perf_counter()
    result = Result(data)
    previous = set(history or ())
    try:
        if mj.mj_versionString() != LIMITS.engine:
            raise ValueError(f"install MuJoCo {LIMITS.engine} for this check")
        walls, shell, nodes, solids = _room(result, cache, previous, embedded, fallback, depth)
        if fallback:
            return result
        built = perf_counter()
        result.timings["shapes"] = built - started
        try:
            spec = _spec(solids, nodes)
            m = spec.compile()
        except (ValueError, RuntimeError, ArithmeticError, mj.FatalError):
            # Identify a bad mesh/inertia without losing the other contacts.
            count = len(solids)
            for name in list(solids):
                try:
                    _spec({name: solids[name]}, nodes).compile()
                except (ValueError, RuntimeError, ArithmeticError, mj.FatalError):
                    result.issue(
                        "solid",
                        [name],
                        f"{name} can't be turned into a solid: cannot form a rigid body, check its thickness and mass",
                        1e6,
                    )
                    del solids[name]
            if count == len(solids):
                raise
            spec = _spec(solids, nodes)
            m = spec.compile()
        movable = {n for n in solids if nodes[n]["extras"]["movable"]}
        d = mj.MjData(m)
        mj.mj_fwdPosition(m, d)
        contacts = Contacts()
        _pairs(contacts, m, d, solids)
        patches = _rectangles(walls)
        _shell(contacts, shell, walls, patches, solids)
        _overlaps(result, contacts, movable)
        _support(result, contacts, movable, solids)
        centres = {n: y_up(d.xipos[i]) for i, n in enumerate(solids, 1)} if settle else {}
        del m, d
        ready = perf_counter()
        result.timings["contacts"] = ready - built
        if settle:
            result = _settle(result, contacts, movable, cache, previous, centres, depth)
        elif whole and not embedded and result.passed:
            del walls, spec, patches, solids, nodes, contacts
            warnings = result.warnings
            result = check(
                result.data,
                cache,
                history=previous,
                # Only collision children changed. Visible planes already passed.
                embedded=True,
                whole=True,
                all_problems=True,
            )
            result.warnings.extend(w for w in warnings if w["kind"] == "placement")
        elif not any(p["kind"] in ("solid", "fit", "overlap", "floating") for p in result.problems):
            if whole or _ends is not None:
                _gravity(result, spec, patches, solids, movable, contacts, ends=_ends)
            else:
                _trials(result, spec, patches, solids, movable, contacts, nodes, cache)
            result.timings["gravity"] = perf_counter() - ready
        if settle:
            for p in result.problems:
                if p["kind"] in ("overlap", "floating", "moved") and movable.intersection(
                    p["objects"]
                ):
                    p["text"] = (
                        p["text"][:-1]
                        + f", left unchanged within the {LIMITS.reach * 1000:g} mm settle limit."
                    )
    except RoomError as exc:
        result.issue("invalid", [], str(exc), 1e6)
    except (
        ArithmeticError,
        ValueError,
        TypeError,
        AttributeError,
        IndexError,
        KeyError,
        RuntimeError,
        OSError,
        mj.FatalError,
    ):
        result.issue(
            "invalid",
            [],
            "Cannot test the GLB, check geometry and metadata",
            1e6,
        )
    result.problems.sort(key=lambda p: -p["severity"])
    result.warnings.sort(key=lambda p: -p["severity"])
    if not all_problems:
        del result.warnings[LIMITS.reports :]
        result.omitted += max(0, len(result.problems) - LIMITS.reports)
        del result.problems[LIMITS.reports :]
    result.timings["total"] = perf_counter() - started
    return result
