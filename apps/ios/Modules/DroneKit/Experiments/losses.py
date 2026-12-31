"""Paired, assumed loss-of-lock stress cases. No aircraft or simulator truth in the guard."""

from math import cos, expm1, hypot, pi, sin, sqrt
from random import Random
from statistics import mean

RNG = Random(20261231)
N = 2000
MODES = ("working", "weak", "lost")
POLICIES = ("down", "hold", "search", "drift")


def trial(i):
    scene = ("room", "corner", "ranch")[i % 3]
    mode = MODES[(i // 3) % 3]
    k = (1, 3)[(i // 9) % 2]
    wind = RNG.uniform(0.1, 0.45)
    angle = RNG.uniform(-pi, pi)
    dx, dz = cos(angle), sin(angle)
    # Coordinates are distances from centre to each edge. Indoor edges are walls.
    far = RNG.uniform(3, 6)
    near = RNG.uniform(0.45, 1.5)
    edges = {
        "room": (far, far, far, far),
        "corner": (near, far, near, far),
        "ranch": (near, 500, 500, 500),
    }[scene]
    normals = (dx, -dx, dz, -dz)
    height = RNG.uniform(0.8, 1.8)
    descent = 0.25 + height / 0.35
    reserve = RNG.uniform(30, 400)
    # An arrival under the aircraft at expiry. Count overlap at touchdown.
    visitor = RNG.choice([0, 0, 0, 0.2, 0.35])
    stays = RNG.uniform(2, 30)
    gain = {"working": 1.0, "weak": 0.5, "lost": 0.0}[mode]

    # Exact integral of v' = k(U-v) with delayed cancellation of gain*k*U.
    def step(t):
        return wind * (t + expm1(-k * t) / k)

    def travel(t):
        return step(t) - gain * step(max(t - 0.35, 0))

    # Horizontal clearance budget at 20 Hz. No commanded speed before loss.
    bound = 0.0
    onset = None
    expiry = None
    drift = None
    for tick in range(1, int(reserve * 20) + 1):
        t = tick / 20
        v = (travel(t) - travel(t - 0.05)) / 0.05
        reading = hypot(round(v * dx, 1), round(v * dz, 1))
        bound = max(bound, (reading + sqrt(3) * 0.09) / 0.91)
        if expiry is None and 0.207 + 0.08 + 0.03 + (bound + 0.45) * t >= min(edges):
            expiry = t
        if reading >= 0.09:
            if onset is None:
                onset = t
            if t - onset >= 1 and expiry is not None:
                drift = t
                break
        else:
            onset = None
        if expiry is not None and t > max(10, expiry + 2):
            break
    assert expiry is not None
    # Persistent outages. Credit no successful reacquisition to the small tilt
    # and 0.2 rad/s turn. The middle policy grants 3 s after edge-bound expiry.
    decisions = (expiry, reserve, min(expiry + 3, reserve), drift or reserve)
    for policy, when in zip(POLICIES, decisions):
        distance = travel(when + descent)
        beyond = max(0, max(distance * n + 0.207 - e for n, e in zip(normals, edges)))
        contact = scene != "ranch" and beyond > 0
        outside = beyond if scene == "ranch" else 0
        overlap = (
            not contact and visitor > 0 and when + descent - expiry <= stays
            and distance - travel(expiry) <= 0.207 + visitor
        )
        yield mode, policy, (contact, overlap, outside > 0, outside, when - expiry)


def main():
    rows = [row for i in range(N) for row in trial(i)]
    print("Assumed paired exposures. Air, occupied touchdown, exits, mean/max metres beyond, mean wait s")
    for group in ("all", *MODES):
        for policy in POLICIES:
            events = [v for m, p, v in rows if p == policy and group in ("all", m)]
            air, occupied, exits, metres, wait = zip(*events)
            print(group, policy, len(events), sum(air), sum(occupied), sum(exits),
                  round(mean(metres), 3), round(max(metres), 2), round(mean(wait), 2))


if __name__ == "__main__":
    main()
