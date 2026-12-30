"""Compare greedy choices with the original eager algorithm, including stable ties."""

from dataclasses import dataclass, replace

import numpy as np

from draw.build import choose, gap_indices, surface, visibility
from draw.contract import Camera, DrawError, SkippedSensor, render_depth
from draw.frames import Frame, sharpness
from register.mesh import Mesh


@dataclass
class Candidate:
    frame: Frame
    window: Camera
    seen: np.ndarray
    sharp: float


def eager(
    target: Camera,
    live: list[Frame],
    scans: list[Frame],
    mesh: Mesh | None,
    points: np.ndarray,
    limit: int,
    strict_scans: bool,
) -> tuple[list[Candidate], list[SkippedSensor]]:
    chosen: list[Candidate] = []
    covered = np.zeros(len(points), bool)

    def rank(c: Candidate) -> tuple:
        m = c.frame.camera.c2w
        # Additional baseline and optical-axis separation break otherwise equal views.
        variety = min(
            (
                np.linalg.norm(m[:3, 3] - f.window.c2w[:3, 3])
                + np.linalg.norm(m[:3, 2] - f.window.c2w[:3, 2])
                for f in chosen
            ),
            default=0,
        )
        alignment = m[:3, 2] @ target.c2w[:3, 2]
        return (
            np.count_nonzero(c.seen & ~covered),
            np.count_nonzero(c.seen),
            c.sharp >= 12,
            variety,
            c.sharp,
            alignment,
            c.frame.sensor,
            c.frame.stamp,
        )

    if limit < 1:
        raise DrawError("over_limit", billed=False)

    def candidates(pool: list[Frame]) -> list[Candidate]:
        result = []
        for raw in pool:
            frame = raw.upright()
            sharp = sharpness(frame.rgb)
            for window in frame.windows():
                seen = visibility(frame, window, points, mesh, scans)
                if frame.live or not len(points) or seen.any():
                    result.append(Candidate(frame, window, seen, sharp))
        return result

    history = candidates(scans)
    quota = max((limit + 1) // 2, limit - len(history))
    strict = strict_scans and live
    groups = [(candidates(live), min(8, limit) if strict else quota)]
    if not strict:
        groups.append((history, limit))
    for group, n in groups:
        while group and len(chosen) < n:
            best = group.pop(max(range(len(group)), key=lambda i: rank(group[i])))
            chosen.append(best)
            covered |= best.seen
    if strict and len(chosen) < limit and not covered.all():
        indices = gap_indices(covered, [c.seen for c in history])
        chosen = [history[i] for i in indices[: limit - len(chosen)]] + chosen
    used = {c.frame.sensor for c in chosen if c.frame.live}
    return chosen, [SkippedSensor(f.sensor, "over_limit") for f in live if f.sensor not in used]


def compare(*args):
    for strict in (False, True):
        compare_mode(args, strict)


def compare_mode(args, strict):
    expected, skips = eager(*args, strict)
    actual, extra = choose(*args, strict_scans=strict)
    assert extra == skips

    def identity(c):
        w = c.window
        return (
            c.frame.sensor,
            c.frame.stamp,
            w.cx,
            w.cy,
            w.fx,
            w.c2w.tobytes(),
            c.sharp,
            c.seen.tobytes(),
        )

    assert list(map(identity, actual)) == list(map(identity, expected))


def test_random_small_rooms():
    from sim.draw import camera

    rng = np.random.default_rng(17)
    target = camera(0)
    rgb = rng.integers(256, size=(24, 32, 3), dtype=np.uint8)
    for i in range(100):
        # Include fully tied windows, hidden surfaces, empty targets and
        # too few visible scans to fill their half.
        triangles = rng.uniform([-2, 0, -2], [2, 2, 2], (8, 3, 3))
        mesh = Mesh(triangles, np.zeros((8, 3, 2)), rgb) if i % 3 else None
        points = rng.uniform([-2, 0, -3], [2, 2, 2], (0 if i % 7 == 0 else 50, 3))

        def frames(n, live):
            result = []
            for j in range(n):
                c = camera(float(rng.integers(-3, 4)))
                if j % 3 == 0:
                    c = replace(c, cx=3000)
                if j % 4 == 0:
                    c = replace(c, fy=400)
                result.append(
                    Frame(
                        str(j),
                        j % 2,
                        rgb if j % 2 else rgb * 0,
                        c,
                        rng.integers(0, 6, size=(8, 12)).astype("f"),
                        moving=live,
                    )
                )
            return result

        scans = frames(rng.integers(0, 10), False)
        if scans:
            scans.append(scans[0])
        compare(target, frames(rng.integers(0, 7), True), scans, mesh, points, i % 8 + 1)


def test_simulated_rooms():
    from sim.draw import MOVE, camera
    from sim.room import world
    from sim.tapo import baseline

    target = camera(0.2)
    rgb = np.zeros((16, 16, 3), np.uint8)
    scans = [Frame(str(i), i, rgb, camera(x)) for i, x in enumerate(np.linspace(-2, 2, 12))]
    live = [replace(f, version=1, sensor=f"live{i}") for i, f in enumerate(scans[:8])]
    for mesh in [
        baseline(),
        baseline(boxes=world(1, [{"at": 1, "op": "move", "name": "chair", "delta": MOVE}])),
    ]:
        points = surface(target, render_depth(mesh, target)[4::8, 4::8])
        for n in [0, 1, 3, 8]:
            compare(target, live[:n], scans, mesh, points, 9)
