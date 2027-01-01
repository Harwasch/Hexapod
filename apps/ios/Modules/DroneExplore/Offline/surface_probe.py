"""Counterfactual home 2 shell projection. No Swift, flight or judge input."""

from math import ceil, cos, dist, pi, sin


def shell():
    # World.swift f302b3e0a, Noise(state: seed + id) for homes:2.
    def sample(i):
        mask = (1 << 64) - 1
        x = (4 + i * 0x9E3779B97F4A7C15) & mask
        x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & mask
        x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & mask
        return ((x ^ (x >> 31)) >> 11) / (1 << 52) - 1

    w, d, h = 3.2 + 0.15 * sample(1), 2.4 + 0.15 * sample(2), 2.7 + 0.2 * sample(3)
    low, size = [-w, 0, -d], [2 * w, h, 2 * d]
    for axis in range(3):
        u, v = (axis + 1) % 3, (axis + 2) % 3
        m, n = ceil(size[u] / 0.32), ceil(size[v] / 0.32)
        for sign in (1, -1):
            p = low.copy()
            if sign < 0:
                p[axis] += size[axis]
            for i in range(m):
                p[u] = low[u] + (i + 0.5) * size[u] / m
                for j in range(n):
                    p[v] = low[v] + (j + 0.5) * size[v] / n
                    yield tuple(p), axis, sign, size[u] * size[v] / (m * n)


def walls():
    for side in range(4):
        a = -side * pi / 2
        for s in (-1, 1):
            q = (0.8 * (cos(a) * s - sin(a)), 1.26, 0.8 * (sin(a) * s + cos(a)))
            for tilt in (0.4 * s, -0.4 * s):
                yield q, a, tilt


def project(views):
    first, pairs = {}, set()
    cells = list(shell())
    for q, a, b in views:
        for p, axis, sign, _ in cells:
            r = dist(p, q)
            if (
                p in pairs
                or not 0.35 <= r <= 5
                or (q[axis] - p[axis]) * sign <= 0.15 * r
            ):
                continue
            x, y, z = (p[k] - q[k] for k in range(3))
            h = sin(a) * x - cos(a) * z
            depth = cos(b) * h + sin(b) * y
            if abs(cos(a) * x + sin(a) * z) * 0.55 >= 0.5 * depth:
                continue
            if abs(cos(b) * y - sin(b) * h) * 0.55 * 16 / 9 >= 0.5 * depth:
                continue
            ray = (x / r, y / r, z / r)
            if p not in first:
                first[p] = ray
            elif sum(u * v for u, v in zip(ray, first[p])) <= cos(pi / 12):
                pairs.add(p)
    ratio = sum(s for p, _, _, s in cells if p in pairs) / sum(s for *_, s in cells)
    return len(first) - len(pairs), len(pairs), round(100 * ratio, 2)


if __name__ == "__main__":
    v = list(walls())
    print("scenario, single patches, pairs, % shell area paired")
    for n in [2, 4, 8, 12, 16]:
        print("prefix", n, project(v[:n]))
    print(
        "omit second station per wall",
        project([a for i, a in enumerate(v) if i % 4 < 2]),
    )
    # Inject four consecutive interruptions after the first upper/lower
    # sweep. Hold framing fixed and vary only the queue mutation.
    print("four misses, clear queue", project(v[:2]))
    print("four misses, discard only interrupted aims", project(v[:2] + v[6:]))
    print("four misses, retry at tail", project(v[:2] + v[6:] + v[2:6]))
