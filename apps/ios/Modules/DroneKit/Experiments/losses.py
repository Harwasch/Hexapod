"""Paired, assumed loss-of-lock stress cases. No aircraft or simulator truth in the guard."""

from dataclasses import dataclass
from math import cos, expm1, hypot, pi, sin, sqrt
from random import Random
from statistics import mean

SEED = 20261231
N = 2000
MODES = ("working", "weak", "lost")
POLICIES = ("Immediate", "Reserve", "Search", "Drift", "Drift + fence")
MIXES = ((0.95, 0.04, 0.01), (0.99, 0.009, 0.001), (0.80, 0.15, 0.05))


@dataclass(frozen=True)
class Outcome:
    air: bool
    outside: float
    wait: float
    people: tuple
    pets: tuple


def exposure(visitor, stays, separation, elapsed, contact):
    """Same arrival and position, changing only how long the visitor stays."""
    overlap = visitor > 0 and not contact and separation <= 0.207 + visitor
    return tuple(int(overlap and elapsed <= duration) for duration in (stays, 120, float("inf")))


def rates(events):
    def per_thousand(values):
        return 1000 * mean(values)

    return (
        per_thousand(e.air for e in events),
        *(per_thousand(e.people[i] for e in events) for i in range(3)),
        *(per_thousand(e.pets[i] for e in events) for i in range(3)),
        per_thousand(e.outside > 0 for e in events),
        mean(e.outside for e in events),
        mean(e.wait for e in events),
    )


def weighted(groups, shares):
    assert len(groups) == len(shares) == 3 and abs(sum(shares) - 1) < 1e-12
    return tuple(sum(p * r for p, r in zip(shares, column))
                 for column in zip(*(rates(g) for g in groups)))


def trial(i, rng, trace=False):
    scene = ("room", "corner", "ranch")[i % 3]
    mode = MODES[(i // 3) % 3]
    k = (1, 3)[(i // 9) % 2]
    wind = rng.uniform(0.1, 0.45)
    angle = rng.uniform(-pi, pi)
    dx, dz = cos(angle), sin(angle)
    # Coordinates are distances from centre to each edge. Indoor edges are walls.
    far = rng.uniform(3, 6)
    near = rng.uniform(0.45, 1.5)
    edges = {
        "room": (far, far, far, far),
        "corner": (near, far, near, far),
        "ranch": (near, 500, 500, 500),
    }[scene]
    normals = (dx, -dx, dz, -dz)
    height = rng.uniform(0.8, 1.8)
    descent = 0.25 + height / 0.35
    reserve = rng.uniform(30, 400)
    # An arrival under the aircraft at expiry. Count overlap at touchdown.
    visitor = rng.choice([0, 0, 0, 0.2, 0.35])
    stays = rng.uniform(2, 30)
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
    changes = []
    # Replay through reserve if the drift test never fires, including the
    # sub-bin tail. The original experiment stopped checking after 10 s.
    for tick in range(1, int(reserve * 20) + 1):
        t = tick / 20
        v = (travel(t) - travel(t - 0.05)) / 0.05
        axes = (round(v * dx, 1), round(v * dz, 1))
        if not changes or changes[-1][1] != axes:
            changes.append((t, axes))
        reading = hypot(*axes)
        bound = max(bound, (reading + sqrt(3) * 0.09) / 0.91)
        if expiry is None and 0.207 + 0.08 + 0.03 + (bound + 0.45) * t >= min(edges):
            expiry = t
            expiry_rate = bound + 0.45
        if reading >= 0.09:
            if onset is None:
                onset = t
            if t - onset >= 1 and expiry is not None:
                drift = t
                break
        else:
            onset = None
    assert expiry is not None
    # Persistent outages. Credit no successful reacquisition to the small tilt
    # and 0.2 rad/s turn. The middle policy grants 3 s after edge-bound expiry.
    # Only the ranch has a separate permission edge in this model. If
    # every wall is also a permission edge, the cap equals Immediate.
    fence = expiry if scene == "ranch" else drift or reserve
    decisions = (expiry, reserve, min(expiry + 3, reserve), drift or reserve, fence)
    if trace:
        print("trial", i, scene, mode, "k", k, "wind", wind, "direction", dx, dz,
              "height", height, "descent", descent, "reserve", reserve)
        print("edges", edges, "visitor", visitor, "stays", stays)
        print("reading changes", changes, "expiry", expiry, "rate", expiry_rate)
        print("terminal axes", wind * (1 - gain) * dx, wind * (1 - gain) * dz)
        lo, hi = 0, reserve + descent
        for _ in range(60):
            t = (lo + hi) / 2
            if travel(t) * dx + 0.207 >= near:
                hi = t
            else:
                lo = t
        print("first hull crossing", hi)
        for t in (0, 0.35, expiry - 0.05, expiry, 1, 2, 5, 10, 120, reserve, reserve + descent):
            print("t", t, "x", travel(t) * dx, "hull minus fence", travel(t) * dx + 0.207 - near)
    for policy, when in zip(POLICIES, decisions, strict=True):
        distance = travel(when + descent)
        beyond = max(0, max(distance * n + 0.207 - e for n, e in zip(normals, edges)))
        contact = scene != "ranch" and beyond > 0
        outside = beyond if scene == "ranch" else 0
        risk = exposure(visitor, stays, distance - travel(expiry), when + descent - expiry, contact)
        result = Outcome(contact, outside, when - expiry,
                         risk if visitor == 0.35 else (0, 0, 0),
                         risk if visitor == 0.2 else (0, 0, 0))
        if trace:
            print(policy, "LAND", when, "ground", when + descent,
                  "x at landing", distance * dx, "outside", outside)
        yield mode, policy, result


def report(rows):
    def group(policy, mode):
        return [e for m, p, e in rows if p == policy and mode in ("all", m)]

    def line(label, policy, values, worst, scale=1):
        air, exits, metres, wait = values[0], *values[-3:]

        def count(value):
            return f"{value * scale:.0f}" if scale != 1 else f"{value:.2f}"

        people = "/".join(map(count, values[1:4]))
        pets = "/".join(map(count, values[4:7]))
        print(f"| {policy} | {label} | {count(air)} | {people} | {pets} | {count(exits)} |"
              f" {metres:.3f} | {worst:.2f} | {wait:.2f} |")

    for policy in POLICIES:
        for mode in (*MODES, "all"):
            events = group(policy, mode)
            line(mode, policy, rates(events), max(e.outside for e in events), len(events) / 1000)
    print()
    for shares in MIXES:
        label = "/".join(f"{100 * p:g}" for p in shares)
        for policy in POLICIES:
            groups = [group(policy, mode) for mode in MODES]
            line(label, policy, weighted(groups, shares), max(e.outside for g in groups for e in g))
    # Paired changes matter even when the aggregate happens to be unchanged.
    pairs = list(zip(group("Drift", "all"), group("Drift + fence", "all"), strict=True))
    for visitor in ("people", "pets"):
        for j in range(3):
            delta = [getattr(b, visitor)[j] - getattr(a, visitor)[j] for a, b in pairs]
            print(visitor, j, "added", delta.count(1), "prevented", delta.count(-1))
    print("exits added", sum(a.outside == 0 < b.outside for a, b in pairs),
          "prevented", sum(b.outside == 0 < a.outside for a, b in pairs))


def main():
    rng = Random(SEED)
    worst = (-1, 0, None)
    rows = []
    for i in range(N):
        state = rng.getstate()
        for row in trial(i, rng):
            rows.append(row)
            if row[1] == "Drift" and row[2].outside > worst[0]:
                worst = (row[2].outside, i, state)
    report(rows)
    rng.setstate(worst[2])
    list(trial(worst[1], rng, trace=True))


if __name__ == "__main__":
    main()
