"""Seeded simulated rooms. Only simulator geometry participates in layout rejection."""

import json
from dataclasses import asdict, dataclass, field
from math import cos, pi, sin
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from draw.build import Candidate, choose, depth_factor
from draw.contract import TARGET, Camera, ContextPhoto, DrawBundle, render
from draw.frames import Frame
from register.mesh import Mesh
from sim.draw import INSTANT
from sim.room import Box, look
from sim.tapo import baseline

from .furnish import COLORS, FIXED, MOVABLE, WALL, furniture, textured

GROUPS = ("base", "hard", "big", "earlier", "fresh")
LAYOUTS = {
    f"{group}-{i + 1}": (kind, 10000 * (g + 1) + i * 1000)
    for g, group in enumerate(GROUPS)
    for i, kind in enumerate((*GROUPS[:4], "hard", "earlier") if group == "fresh" else [group] * 4)
}
MIN_PIXELS = 12000


@dataclass
class Room:
    seed: int
    static: list[Box]
    old: list[list[Box]]
    new: list[list[Box]]
    target: Camera
    cameras: dict[str, Camera]
    pixels: list[int] = field(default_factory=list)

    def boxes(self, current: bool) -> list[Box]:
        return self.static + [b for g in (self.new if current else self.old) for b in g]


def bounds(parts: list[Box]) -> np.ndarray:
    points = np.vstack([p.vertices() for p in parts])
    return np.array([points.min(0), points.max(0)])


def outside(c: Camera, parts: list[Box]) -> bool:
    """A separating frustum plane excludes even the space between the parts."""
    x, y, z = ((np.vstack([b.vertices() for b in parts]) - c.c2w[:3, 3]) @ c.c2w[:3, :3]).T
    return any(
        np.all(t < 0)
        for t in (
            z,
            c.cx * z + c.fx * x,
            c.cx * z - c.fx * x,
            c.cy * z + c.fy * y,
            c.cy * z - c.fy * y,
        )
    )


def sample(seed: int, kind: str, count: int, primary: str, fresh: bool) -> Room | None:
    rng = np.random.default_rng(seed)
    u = rng.uniform
    big = kind == "big"
    half = np.array([u(5.3, 6.4), u(4.4, 5.3)] if big else [u(3.55, 4.45), u(2.95, 3.65)])
    w, d = half
    h = u(2.85, 3.55)
    f = round(u(700, 900) * (1.24 if big else 1))
    floor, tint = [("boards", 0xB88C65), ("tiles", 0xCCC6BF), ("carpet", 0x928988)][rng.integers(3)]
    walls = [0xE6DED1, 0xD1E0DC, 0xE2D4BF, 0xAEC1CC, 0xDED6D3, 0xDDDDBE]
    static = [
        Box(floor, (0, -0.05, 0), (2 * w, 0.1, 2 * d), tint),
        Box("ceiling", (0, h + 0.05, 0), (2 * w, 0.1, 2 * d), 0xFFF9EF),
    ]
    for sign in (-1, 1):
        static.extend(
            [
                Box("wall", (0, h / 2, sign * (d + 0.05)), (2 * w, h, 0.1), int(rng.choice(walls))),
                Box("wall", (sign * (w + 0.05), h / 2, 0), (0.1, h, 2 * d), int(rng.choice(walls))),
            ]
        )
    # Draw the target from the interior or perimeter. Lay out the moves in
    # metres across its field of view, independently of the walls.
    theta = u(-np.pi, np.pi)
    radial = np.array([cos(theta), sin(theta)])
    high = rng.random() < 0.5
    eye = radial / max(abs(radial) / half) * u(0.86 if high else 0.38, 0.95)
    forward = u(-0.53, 0.53, 2) * half - eye
    forward /= np.linalg.norm(forward)
    right = np.array([-forward[1], forward[0]])
    focus = eye + forward * u(3.65 if big else 2.55, 5.1 if big else 3.85)
    if np.any(abs(focus) > half - 0.85):
        return None

    def camera(pos: np.ndarray, height: float, aim: np.ndarray, y: float) -> Camera:
        pose = look((pos[0], height, pos[1]), (aim[0], y, aim[1]))
        return Camera.from_pose7(pose, width=1280, height=720, fx=f, fy=f, cx=640, cy=360)

    target = camera(eye, u(2.26, h - 0.18) if high else u(1.36, 1.85), focus, u(0.42, 1.08))
    side = int(rng.choice([-1, 1]))
    palette = rng.permutation(COLORS).tolist()
    old: list[list[Box]] = []
    new: list[list[Box]] = []
    secondary = rng.choice([item for item in MOVABLE if item != primary])
    for j, item in enumerate((primary, secondary)[:count]):
        lateral = u(1.0, 1.45) if count == 2 or kind in ("hard", "earlier") else u(-0.85, 0.85)
        mid = focus + side * (1 - 2 * j) * right * lateral + forward * u(-0.44, 0.44)
        delta = right * u(0.95, 1.39) * rng.choice([-1, 1]) + forward * u(-0.45, 0.45)
        scale, yaw = u(0.92, 1.15), u(-np.pi, np.pi)
        turn = u(0.45, 1.4) if rng.random() < 0.5 else 0
        for group, t in ((old, -0.5), (new, 0.5)):
            x, z = mid + t * delta
            group.append(furniture(str(item), palette[j], scale, x, z, yaw + t * turn))
    occupied: list[np.ndarray] = []
    for parts in old + new:
        a = bounds(parts)
        if not fits(a, half, occupied):
            return None
        occupied.append(a)
    if not furnish(static, half, occupied, rng):
        return None

    def clear(pos: np.ndarray, height: float) -> bool:
        xyz = np.array([pos[0], height, pos[1]])
        return bool(
            np.all(abs(pos) < half - 0.08)
            and not any(np.all(xyz > a[0] - 0.08) and np.all(xyz < a[1] + 0.08) for a in occupied)
        )

    # Require some setting in the frame, even in the largest rooms.
    centres = np.array([b.center for b in static[6:]])
    local = (centres - target.c2w[:3, 3]) @ target.c2w[:3, :3]
    inside = (abs(local[:, :2]) * f < local[:, 2:] * [620, 340]).all(1)
    if len({b.name for b, ok in zip(static[6:], inside, strict=True) if ok}) < 2:
        return None
    if not clear(eye, target.c2w[1, 3]):
        return None
    cameras: dict[str, Camera] = {}
    n = 8 if fresh or big else 4
    previous, current = [np.array(g[0][0].center)[[0, 2]] for g in (old, new)]
    for source, total in (("S", n + 2), ("L", n), ("P", 2 if kind == "earlier" or fresh else 0)):
        for i in range(total):
            for _ in range(60):
                height = u(1.38, h - 0.17)
                aim = focus + u(-0.86, 0.86, 2)
                # Stratify around the scene, including viewpoints beyond
                # the target's far side. Keep some near its viewing axis.
                angle = (i + u(-0.31, 0.31)) * 2 * np.pi / total
                direction = sin(angle) * right - cos(angle) * forward
                reach = np.min(
                    (half - np.sign(direction) * focus) / np.maximum(abs(direction), 1e-6)
                )
                pos = focus + direction * reach * u(0.61, 0.95)
                if source == "S" and kind == "hard" and i == 0:
                    pos = previous + 1.22 * direction
                    aim = previous
                    height = u(1.35, 1.72)
                elif source == "P":
                    pos = current + forward * u(-2.9, -1.9) + right * (2 * i - 1) * u(0.52, 1.12)
                    aim = current
                elif source == "L" and kind == "hard":
                    pos = u(-0.94, 0.94, 2) * half
                    if (
                        min(np.linalg.norm(pos - q) for q in (previous, current)) < 3.6
                        or (pos - focus) @ right * side > 0
                    ):
                        continue
                    aim = (current + focus) / 2 + u(-0.5, 0.5, 2)
                elif source == "L" and kind == "earlier":
                    pos = u(-0.93, 0.93, 2) * half
                    aim = focus - side * right * u(1.75, 3.6) + forward * u(-0.8, 1.1)
                if not clear(pos, height) or np.linalg.norm(pos - aim) < 1.2:
                    continue
                c = camera(pos, height, aim, u(0.49, 0.92))
                if source == "L" and kind == "earlier" and not outside(c, old[0] + new[0]):
                    continue
                cameras[f"{source}{i}"] = c
                break
            else:
                return None
    return Room(seed, static, old, new, target, cameras)


def fits(a: np.ndarray, half: np.ndarray, occupied: list[np.ndarray]) -> bool:
    return bool(
        np.all(abs(a[:, [0, 2]]) < half - 0.01)
        and not any(np.all(a[1] + 0.03 > b[0]) and np.all(b[1] + 0.03 > a[0]) for b in occupied)
    )


def furnish(
    static: list[Box], half: np.ndarray, occupied: list[np.ndarray], rng: np.random.Generator
) -> bool:
    """Place a random subset. Wall items face inward, free pieces can turn."""
    u = rng.uniform
    wanted = rng.integers(6, 11)
    placed = 0
    for name in rng.permutation(FIXED):
        color = int(rng.choice(COLORS))
        size = u(0.85, 1.1)
        against_wall = name in WALL or (name != "rug" and rng.random() < 0.45)
        for _ in range(12):
            if against_wall:
                angle = int(rng.integers(4)) * pi / 2
                axis = 0 if abs(sin(angle)) > 0.5 else 1
                direction = sin(angle) if axis == 0 else cos(angle)
                a = bounds(furniture(str(name), color, size, 0, 0, angle))
                centre = (half - abs(a[:, [0, 2]]).max(0) - 0.04) * u(-1, 1, 2)
                centre[axis] = (
                    -half[axis] + 0.04 - a[0, axis * 2]
                    if direction > 0
                    else half[axis] - 0.04 - a[1, axis * 2]
                )
            else:
                angle = u(-np.pi, np.pi)
                centre = half * u(-0.85, 0.85, 2)
            parts = furniture(str(name), color, size, centre[0], centre[1], angle)
            a = bounds(parts)
            if fits(a, half, [] if name == "rug" else occupied):
                if name != "rug":
                    occupied.append(a)
                static.extend(parts)
                placed += 1
                break
        if placed == wanted:
            return True
    return False


def small(c: Camera, scale: int = 4) -> Camera:
    return Camera(
        c.width // scale,
        c.height // scale,
        c.fx / scale,
        c.fy / scale,
        c.cx / scale,
        c.cy / scale,
        c.c2w,
    )


def visible(room: Room, mesh: Mesh, camera: Camera, groups: list[list[Box]]) -> list[np.ndarray]:
    # Simulator-only acceptance. Z-test isolated pieces against the furnished room.
    start = 12 * len(room.static)
    back = render(Mesh(mesh.triangles[:start], mesh.uv[:start], mesh.texture), camera).depth
    masks = []
    for parts in groups:
        end = start + 12 * len(parts)
        z = render(Mesh(mesh.triangles[start:end], mesh.uv[start:end], mesh.texture), camera).depth
        silhouette = z > 0
        visible_pixels = silhouette & ((z < back) | (back == 0))
        # A visible sliver of a large object could pass the area test alone.
        if visible_pixels.sum() < 0.85 * silhouette.sum():
            visible_pixels[:] = False
        masks.append(visible_pixels)
        start = end
    return masks


def layout(name: str) -> Room:
    kind, start = LAYOUTS[name]
    count = 2 if kind != "earlier" and int(name[-1]) % 2 == 0 else 1
    # Cycle a shuffled catalogue so rejection cannot favour compact objects.
    cycle, index = divmod(list(LAYOUTS).index(name), len(MOVABLE))
    primary = str(np.random.default_rng(cycle).permutation(MOVABLE)[index])
    for seed in range(start, start + 1000):
        room = sample(seed, kind, count, primary, name.startswith("fresh"))
        if room is None:
            continue
        # Reject clipped silhouettes cheaply before texturing the room.
        corners = np.vstack([b.vertices() for g in room.old + room.new for b in g])
        if np.any((corners - room.target.c2w[:3, 3]) @ room.target.c2w[:3, 2] <= 0.1):
            continue
        uv = room.target.project(corners)[:, :2]
        if np.any(uv < 14) or np.any(uv > np.array(TARGET) - 14):
            continue
        before = baseline(seed, boxes=room.boxes(False))
        now = baseline(seed, boxes=room.boxes(True))
        masks = visible(room, before, small(room.target), room.old) + visible(
            room, now, small(room.target), room.new
        )
        if min(m.sum() * 16 for m in masks) < MIN_PIXELS * 1.1 or np.max(np.sum(masks, axis=0)) > 1:
            continue
        if (
            kind == "hard"
            and visible(room, before, small(room.cameras["S0"]), room.old)[0].sum() * 16 < 45000
        ):
            continue
        if kind == "earlier" and any(
            visible(room, now, small(room.cameras[f"P{i}"]), room.new)[0].sum() * 16 < 15000
            for i in range(2)
        ):
            continue
        if kind != "earlier":
            coverage = np.array(
                [
                    np.sum(visible(room, now, small(c), room.new), axis=(1, 2)) * 16
                    for k, c in room.cameras.items()
                    if k.startswith("L")
                ]
            )
            if np.any((coverage >= 3500).sum(0) < 2):
                continue
        if kind in ("hard", "base"):
            # Preview coverage before rendering the full pool. Sharpness is
            # constant here, verify the selected full-resolution photos below.
            frames = [
                Frame(k, 0, np.zeros((4, 4, 3), "B"), c, moving=k.startswith("L"))
                for k, c in room.cameras.items()
                if not k.startswith("P")
            ]
            s, l = select(
                room.target,
                before,
                [p for p in frames if p.live],
                [p for p in frames if not p.live],
            )
            ids = [p.frame.sensor for p in s[:4]]
            if kind == "hard":
                if "S0" not in ids or np.logical_or.reduce([p.seen for p in l]).mean() > 0.93:
                    continue
                if not name.startswith("fresh") and gaps(s, l) in ([], ids[:2], ids):
                    continue
            elif any(
                np.logical_or.reduce([p.seen for p in group]).mean() <= 0.75 for group in (s, l)
            ):
                continue
        # The preview is just a cheap rejection pass. Count only rays that
        # belong to exactly one silhouette across both states at full size.
        masks = visible(room, before, room.target, room.old) + visible(
            room, now, room.target, room.new
        )
        unique = np.sum(masks, axis=0) == 1
        room.pixels = [int(np.count_nonzero(m & unique)) for m in masks]
        if min(room.pixels) >= MIN_PIXELS:
            return room
    raise ValueError(f"No valid layout for {name}")


def estimate(z: np.ndarray, seed: int) -> np.ndarray:
    """Smooth correlated relative bias, depth-dependent bias and soft depth steps.

    Cached measurements (six cameras) had 1.4–3% median residuals, with
    3.6–6.9% medians within three pixels of depth edges.
    """
    rng = np.random.default_rng(seed)
    field = cv2.resize(rng.normal(size=(5, 9)).astype("f"), TARGET, interpolation=cv2.INTER_CUBIC)
    bias = field * 0.035 + np.tanh(z - np.median(z)) * rng.uniform(-0.037, 0.037)
    blurred = cv2.GaussianBlur(z, (0, 0), 2.6)
    return ((z * 0.48 + blurred * 0.52) * (1 + bias) * rng.uniform(0.548, 0.564)).astype("f")


def gaps(scans: list[Candidate], live: list[Candidate]) -> list[str]:
    """Require at least 1% additional target coverage per scan (ignore slivers)."""
    covered = np.logical_or.reduce([p.seen for p in live])
    ids = []
    for p in scans:
        if np.count_nonzero(p.seen & ~covered) >= len(covered) * 0.01:
            ids.append(p.frame.sensor)
            covered |= p.seen
    return ids


def select(
    target: Camera, before: Mesh, live: list[Frame], scans: list[Frame]
) -> tuple[list[Candidate], list[Candidate]]:
    stale = render(before, target)
    z = stale.depth[4::8, 4::8]
    y, x = np.nonzero(z)
    points = target.unproject(np.column_stack([8 * x + 4.5, 8 * y + 4.5, z[y, x]]))
    selected, _ = choose(target, live, scans, before, points, 2 * len(live))
    s = [p for p in selected if not p.frame.live]
    l = [p for p in selected if p.frame.live]
    assert len(s) == len(l) == len(live)
    return s, l


def build(root: Path, name: str) -> None:
    room = layout(name)
    folder = root / "cases" / name
    folder.mkdir(parents=True, exist_ok=True)
    before = textured(room.seed, boxes=room.boxes(False))
    now = textured(room.seed, boxes=room.boxes(True))
    target = room.target
    stale = render(before, target)
    Image.fromarray(stale.rgb).save(folder / "stale.png")
    Image.fromarray(render(now, target).rgb).save(folder / "truth.png")
    scans: list[Frame] = []
    live: list[Frame] = []
    photos = []
    factors = {}
    for i, (key, c) in enumerate(room.cameras.items()):
        scan = key.startswith("S")
        r = render(before if scan else now, c)
        offset = -60000 if scan else -3500 if key.startswith("P") else 0
        frame = Frame(key, INSTANT + offset, r.rgb, c, r.depth if scan else None, moving=not scan)
        if not scan:
            raw = estimate(r.depth, room.seed * 100 + i)
            np.save(folder / f"{key}.npy", raw)
            factors[key] = depth_factor(c, raw, before, [])
        if not key.startswith("P"):
            (scans if scan else live).append(frame)
        photos.append(
            ContextPhoto(
                r.rgb,
                c,
                r.depth,
                "scan" if scan else "live",
                key,
                frame.stamp,
                offset,
                "model3d" if scan else "sensor",
            )
        )
    s, l = select(target, before, live, scans)
    if LAYOUTS[name][0] == "hard":
        assert "S0" in [p.frame.sensor for p in s[:4]]
    pool = DrawBundle(target, photos, INSTANT, simulated=True)
    pool.save(folder)
    meta = {
        "seed": room.seed,
        "kind": LAYOUTS[name][0],
        "pixels": room.pixels,
        "scale": factors,
        "S": [p.frame.sensor for p in s],
        "L": [p.frame.sensor for p in l],
        "P": [k for k in factors if k.startswith("P")],
        "gaps": gaps(s[:4], l[:4]),
        "coverage": [
            float(np.logical_or.reduce([p.seen for p in group]).mean()) for group in (s, l)
        ],
        "static": [asdict(b) for b in room.static],
        "old": [[asdict(b) for b in g] for g in room.old],
        "new": [[asdict(b) for b in g] for g in room.new],
    }
    (folder / "room.json").write_text(json.dumps(meta, indent=2))
    print(name, "built", flush=True)
