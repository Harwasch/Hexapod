"""Fallback gait: footholds and a body pose from the root path alone.

Used when a timeline gives only the robot's root (no `feet` or `body`), and by the robot's
own tests on a synthetic slope. A port of rover.ts gaitAt: an alternating tripod driven by
distance walked, each foothold the nominal stance at the pose half a step ahead.
"""

from __future__ import annotations

import bisect
import math

from . import kinematics as K
from . import spec

STRIDE = 0.24  # longest half-cycle of the gait, metres of body travel
TURN_R = 0.45  # turning counts as walking at this radius


def _neutral(root, heading: float, i: int, terrain) -> list[float]:
    fx, fy = spec.FEET[i]
    c, s = math.cos(heading), math.sin(heading)
    x = root[0] + fx * c - fy * s
    y = root[1] + fx * s + fy * c
    return [x, y, terrain.height(x, y) + spec.FOOT_R]


def synth_feet(frames: list[dict], terrain) -> None:
    """Fill `robot.feet` (and `robot.body` if missing) of each frame in place."""
    n = len(frames)
    roots = [fr["robot"]["root"] for fr in frames]
    heads = [fr["robot"].get("heading", 0.0) for fr in frames]
    s = [0.0] * n
    for f in range(1, n):
        dh = (heads[f] - heads[f - 1] + math.pi) % (2 * math.pi) - math.pi
        s[f] = s[f - 1] + math.hypot(roots[f][0] - roots[f - 1][0],
                                     roots[f][1] - roots[f - 1][1]) + TURN_R * abs(dh)
    # Walks: runs of frames over which the distance keeps growing.
    walks = []
    f = 1
    while f < n:
        if s[f] - s[f - 1] > 1e-6:
            a = f - 1
            while f < n and s[f] - s[f - 1] > 1e-6:
                f += 1
            walks.append((a, f - 1))
        else:
            f += 1

    def pose_at(dist: float, a: int, b: int):
        k = bisect.bisect_left(s, dist, a, b + 1)
        k = min(max(k, a + 1), b)
        t = K.clamp((dist - s[k - 1]) / max(s[k] - s[k - 1], 1e-9))
        r = [roots[k - 1][j] + (roots[k][j] - roots[k - 1][j]) * t for j in range(2)]
        h = heads[k - 1] + (heads[k] - heads[k - 1]) * t
        return r, h

    walk_of = [None] * n
    for w, (a, b) in enumerate(walks):
        for g in range(a, b + 1):
            walk_of[g] = w
    for f in range(n):
        r = frames[f]["robot"]
        w = walk_of[f]
        feet = []
        if w is None:
            for i in range(6):
                feet.append({"pos": _neutral(roots[f], heads[f], i, terrain), "planted": True,
                             "hold": -1 - f if f == 0 else -1})
            r["feet"] = feet
        else:
            a, b = walks[w]
            s0, s1 = s[a], s[b]
            nsw = max(1, math.ceil((s1 - s0) / STRIDE)) + 1
            delta = (s1 - s0) / (nsw - 1)

            def bnd(k, s0=s0, s1=s1, nsw=nsw, delta=delta):
                return s0 if k <= 0 else s1 if k >= nsw else s0 + delta / 2 + (k - 1) * delta

            def hold(k, j, a=a, b=b, s0=s0, s1=s1, bnd=bnd, delta=delta):
                d = s0 if j < 0 else min(bnd(j + 1) + delta / 2, s1)
                rr, hh = pose_at(d, a, b)
                return _neutral(rr, hh, k, terrain)

            sf = s[f]
            i = 0 if sf < s0 + delta / 2 else min(nsw - 1, 1 + math.floor((sf - s0 - delta / 2) / delta))
            u = K.clamp((sf - bnd(i)) / max(bnd(i + 1) - bnd(i), 1e-9))
            swinging = i % 2
            for k in range(6):
                if spec.TRIPOD[k] == swinging:
                    p0, p1 = hold(k, i - 2), hold(k, i)
                    e = K.min_jerk(u)
                    pos = [p0[j] + (p1[j] - p0[j]) * e for j in range(3)]
                    st = u <= 0 or u >= 1
                    hid = w * 1000 + (i if u >= 1 else i - 2)
                    feet.append({"pos": pos, "planted": st, "hold": hid if st else -1})
                else:
                    feet.append({"pos": hold(k, i - 1), "planted": True, "hold": w * 1000 + i - 1})
            r["feet"] = feet
        if "body" not in r:
            r["body"] = synth_body(roots[f], heads[f], terrain)


def synth_body(root, heading: float, terrain) -> dict:
    """Body over the nominal stance: height from the ground under it, a third of the
    slope let into pitch and roll."""
    hs = [_neutral(root, heading, i, terrain)[2] - spec.FOOT_R for i in range(6)]
    z = sum(hs) / 6 + spec.CENTER_HEIGHT
    e = 0.35
    gx = (terrain.height(root[0] + e, root[1]) - terrain.height(root[0] - e, root[1])) / (2 * e)
    gy = (terrain.height(root[0], root[1] + e) - terrain.height(root[0], root[1] - e)) / (2 * e)
    c, s = math.cos(heading), math.sin(heading)
    fwd = gx * c + gy * s
    side = -gx * s + gy * c
    pitch = math.atan(fwd) * 0.33  # nose up on an uphill (timeline convention)
    roll = math.atan(side) * 0.33  # left side up where the ground rises to the left
    from mathutils import Euler

    q = Euler((roll, -pitch, heading), "XYZ").to_quaternion()
    return {"pos": [root[0], root[1], z], "quat": list(q), "pitch": pitch, "roll": roll}
