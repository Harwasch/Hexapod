"""Paired, simulated permanent camera outages. All rates and disturbances are assumed."""

from collections import deque
from math import cos, expm1, hypot, pi, sin, sqrt
from random import Random

LIMITS = (0, 5, 10, 20, 30)
WEIGHTS = (0.95, 0.04, 0.01)


def moving(x, z, elapsed):
    # Signed FC grid integral, including half-step, bias and noise on both axes.
    return elapsed >= 2 and max(abs(x), abs(z)) > 0.09 * elapsed + 1e-9


def overlaps(touchdown, arrival, separation):
    return 0 <= touchdown - arrival <= 120 and separation <= 0.207 + 0.35


def one(i):
    rng = Random(20261231 + i)
    noise = Random(5 + i)
    scene = i % 3
    mode = (i // 3) % 3
    gain = (1, 0.5, 0)[mode]
    k = (1, 3)[(i // 9) % 2]
    wind = rng.uniform(0.03, 0.45)
    theta = rng.uniform(-pi, pi)
    dx, dz = cos(theta), sin(theta)
    far, near = rng.uniform(3, 6), rng.uniform(0.45, 1.5)
    edges = ((far,)*4, (near, far, near, far), (near, 500, 500, 500))[scene]
    height = rng.uniform(0.8, 1.8)
    descent = 0.25 + height / 0.35
    reserve = rng.uniform(30, 400)
    arrival = rng.uniform(-30, 60)
    phase, scale = noise.uniform(-pi, pi), noise.uniform(0.91, 1.09)

    def step(t):
        return wind * (t + expm1(-k*t) / k)

    def travel(t):
        return step(max(t, 0)) - gain * step(max(t - 0.35, 0))

    peak = x = z = 0.0
    expiry = None
    early = reserve
    history = deque([(0, 0)])
    for tick in range(1, 801):
        t = tick / 20
        v = (travel(t) - travel(t - 0.05)) * 20 * scale
        a = phase + t / 23
        vx = round(v*dx + 0.025*sin(a) + noise.uniform(-0.015, 0.015), 1)
        vz = round(v*dz + 0.025*sin(a+4) + noise.uniform(-0.015, 0.015), 1)
        vy = round(0.025*sin(a+2) + noise.uniform(-0.015, 0.015), 1)
        peak = max(peak, (hypot(vx, vy, vz) + sqrt(3)*0.09) / 0.91)
        radius = 0.207 + 0.08 + 0.03 + (peak + 0.45)*t
        if expiry is None and radius >= min(height, min(edges)):
            expiry = t
        x += vx / 20
        z += vz / 20
        history.append((x, z))
        if len(history) > 40:
            old_x, old_z = history.popleft()
            if moving(x - old_x, z - old_z, 2):
                early = min(early, t)
        if expiry is not None and (early <= t or t >= expiry + max(LIMITS)):
            break
    assert expiry is not None
    for limit in LIMITS:
        when = min(expiry + limit, early, reserve)
        touchdown = when + descent
        d = travel(touchdown)
        beyond = max(0, max(d*n + 0.207 - e for n, e in zip((dx,-dx,dz,-dz), edges)))
        contact = scene != 2 and beyond > 0
        outside = beyond if scene == 2 else 0
        person = not contact and overlaps(touchdown, arrival, d - travel(arrival))
        # Separate transient sensitivity. Lock returns after 2 s and
        # requires 0.5 s of consistent images before cancelling descent.
        recovered = when > 2.5 and all(travel(2.5)*n + 0.207 < e
            for n, e in zip((dx,-dx,dz,-dz), edges))
        yield mode, limit, (outside > 0, contact, person, recovered, outside, d)


def price(count=2000, shares=WEIGHTS):
    groups = {(t, m): [] for t in LIMITS for m in range(3)}
    for i in range(count):
        for mode, t, row in one(i):
            groups[t, mode].append(row)
    rows = []
    for t in LIMITS:
        rates = [sum(1000 * w * sum(v[j] for v in groups[t, m]) / len(groups[t, m])
                     for m, w in enumerate(shares)) for j in range(4)]
        worst, distance = [max(v[j] for m in range(3) for v in groups[t, m]) for j in (4, 5)]
        rows.append(dict(limit=t, exits=rates[0], contacts=rates[1], visitors=rates[2],
                         recovered=rates[3], worst=worst, distance=distance))
    return rows


if __name__ == "__main__":
    for row in price():
        print("|", row["limit"], "|", " | ".join(f"{x:.2f}" for x in (
            row["exits"], row["contacts"], *(row["visitors"]*p for p in (0.4, 0.05, 0.02)),
            row["worst"], row["distance"], row["recovered"])), "|")
