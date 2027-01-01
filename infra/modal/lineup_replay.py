"""Replay how the line-up weighs its matches, on saved spots. Numpy only, prints numbers only.

    python replay.py spots.npz

The .npz holds four arrays, by name or in this order: a (N,3) spot in scan 2's own frame,
b (N,3) the same spot in scan 1's own frame, pa (N) photo in scan 2, pb (N) photo in scan 1.
Metres, +Y up. Poses printed take scan 2's frame to scan 1's.
"""
import sys

import numpy as np

REPEATS = 100
LIVE = {"stands now": (0.0524, 0.0076, 0.1238, 0.366), "old best": (0.0631, -0.0068, 0.1352, 0.935),
        "new line-up": (0.0742, -0.0157, 0.1200, 1.432)}


def load(path):
    with np.load(path, allow_pickle=False) as z:
        names = ["a", "b", "pa", "pb"] if {"a", "b", "pa", "pb"} <= set(z.files) else z.files[:4]
        a, b, pa, pb = (z[n] for n in names)
    a, b = np.asarray(a, float), np.asarray(b, float)
    pa, pb = np.asarray(pa).ravel(), np.asarray(pb).ravel()
    assert a.shape == b.shape and a.shape[1] == 3 and len(pa) == len(pb) == len(a), "bad shapes"
    ok = np.isfinite(a).all(1) & np.isfinite(b).all(1)
    return a[ok], b[ok], pa[ok], pb[ok]


def level(a, b, w):
    w = w / w.sum()
    ma, mb = w @ a, w @ b
    x, y = a - ma, b - mb
    t = np.arctan2((w * (y[:, 0] * x[:, 2] - y[:, 2] * x[:, 0])).sum(),
                   (w * (y[:, 0] * x[:, 0] + y[:, 2] * x[:, 2])).sum())
    c, s = np.cos(t), np.sin(t)
    r = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return r, mb - r @ ma


def rigid(a, b, w):
    w = w / w.sum()
    ma, mb = w @ a, w @ b
    u, _, vt = np.linalg.svd(((b - mb) * w[:, None]).T @ (a - ma))
    r = u @ np.diag([1, 1, np.linalg.det(u @ vt)]) @ vt
    return r, mb - r @ ma


def flat(r, t):
    """What the line-up keeps of a fit: the heading, and the shift at the scan's start."""
    h = np.arctan2(r[0, 2], r[2, 2])
    c, s = np.cos(h), np.sin(h)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), t


def heading(r):
    return np.degrees(np.arctan2(r[0, 2], r[2, 2]))


def groups(*keys):
    return np.unique(np.column_stack(keys), axis=0, return_inverse=True)[1].ravel()


def weights(kind, a, b, pa, pb):
    if kind == "spot":
        return np.ones(len(a))
    if kind == "pair":
        g = groups(pa, pb)
    elif kind == "photo":
        one, two = groups(pa), groups(pb)
        return 1 / np.sqrt(np.bincount(one)[one] * np.bincount(two)[two])
    else:
        g = groups(np.floor(b / 0.25).astype(int))
    return 1 / np.bincount(g)[g]


def solve(a, b, w, fit, start):
    """As the live code: matches within 10, then 6, then 6 cm."""
    r, t = start
    for radius in (0.1, 0.06, 0.06):
        keep = np.linalg.norm(a @ r.T + t - b, axis=1) < radius
        if keep.sum() < 12:
            return None
        r, t = fit(a[keep], b[keep], w[keep])
    return flat(r, t)


def first(a, b, pa, pb):
    """The live start: the one photo pair whose own fit most others agree with."""
    g = groups(pa, pb)
    n = np.bincount(g)
    own = []
    for k in np.nonzero(n >= 15)[0]:
        i = g == k
        r, t = rigid(a[i], b[i], np.ones(i.sum()))
        for _ in range(2):
            e = np.linalg.norm(a[i] @ r.T + t - b[i], axis=1)
            if (e < 0.06).sum() < 12:
                break
            r, t = rigid(a[i][e < 0.06], b[i][e < 0.06], np.ones((e < 0.06).sum()))
        own.append((r, t, n[k]))
    if not own:
        return rigid(a, b, np.ones(len(a)))
    middle = a.mean(0)
    spot = np.array([r @ middle + t for r, t, _ in own])
    turn = np.array([heading(r) for r, _, _ in own])
    size = np.array([c for _, _, c in own])
    votes = [size[(np.linalg.norm(spot - spot[k], axis=1) < 0.1) & (abs(turn - turn[k]) < 3)].sum()
             for k in range(len(own))]
    return own[int(np.argmax(votes))][:2]


def score(pose, a, b):
    gap = 100 * np.linalg.norm(a @ pose[0].T + pose[1] - b, axis=1)
    d = np.linalg.norm(a, axis=1)
    lo, hi = np.quantile(d, [0.2, 0.8])
    return [np.median(gap), np.quantile(gap, 0.95), np.median(gap[d <= lo]), np.median(gap[d >= hi])]


def line(name, pose, a, b):
    t = 100 * pose[1]
    print(f"{name:34s} heading {heading(pose[0]):+.2f}  shift {t[0]:+.1f} {t[1]:+.1f} {t[2]:+.1f} cm"
          "  gap med/95/near/far " + " ".join(f"{v:.2f}" for v in score(pose, a, b)))


METHODS = [(f, w) for f in (rigid, level) for w in ("spot", "pair", "photo", "block")]


def main(path):
    a, b, pa, pb = load(path)
    pair = groups(pa, pb)
    count = np.bincount(pair)
    print(f"{len(a)} spots, {len(count)} pairs, {len(np.unique(pa))} x {len(np.unique(pb))} photos")
    print("spots per pair, 10/50/90%:", np.quantile(count, [0.1, 0.5, 0.9]).round().astype(int))
    busiest = np.sort(count)[::-1]
    print(f"busiest tenth of pairs holds {100 * busiest[: max(1, len(count) // 10)].sum() / len(a):.0f}% of spots")
    print("\nGiven poses, on all spots")
    for name, (x, y, z, h) in LIVE.items():
        c, s = np.cos(np.radians(h)), np.sin(np.radians(h))
        line(name, (np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), np.array([x, y, z])), a, b)
    print("\nFitted on all spots (rigid, spot = the live way)")
    start = first(a, b, pa, pb)
    for fit, kind in METHODS:
        pose = solve(a, b, weights(kind, a, b, pa, pb), fit, start)
        if pose:
            line(f"{fit.__name__}, each {kind} the same", pose, a, b)

    print(f"\nFitted on few photos, scored on the pairs left out. {REPEATS} draws each.")
    print("heading 10/50/90%, then gap median: typical, worst tenth; far fifth: typical, worst tenth")
    rng = np.random.default_rng(0)
    news = np.unique(pa)

    def photos(n):
        """n photos of scan 2, and the n of scan 1 that share the most pairs with them."""
        mine = rng.choice(news, min(n, len(news)), replace=False)
        i = np.isin(pa, mine)
        seen, many = np.unique(pb[i], return_counts=True)
        return i & np.isin(pb, rng.permutation(seen)[:n])

    def pairs(n):
        return np.isin(pair, rng.choice(len(count), min(n, len(count)), replace=False))

    cases = [("12 x 12 photos", photos, 12), ("25 x 25 photos", photos, 25),
             ("36 pairs", pairs, 36), ("72 pairs", pairs, 72), ("120 pairs", pairs, 120)]
    for label, draw, n in cases:
        results = {m: [] for m in METHODS}
        used = []
        for _ in range(REPEATS):
            i = draw(n)
            if i.sum() < 200 or (~i).sum() < 200:
                continue
            used.append((len(np.unique(pair[i])), i.sum()))
            args = a[i], b[i], pa[i], pb[i]
            begin = first(*args)
            for m in METHODS:
                pose = solve(a[i], b[i], weights(m[1], *args), m[0], begin)
                if pose:
                    got = score(pose, a[~i], b[~i])
                    results[m].append((heading(pose[0]), got[0], got[3]))
        if not used:
            print(f"{label}: too few spots")
            continue
        u = np.median(used, axis=0)
        print(f"{label}: {len(used)} draws, {u[0]:.0f} pairs and {u[1]:.0f} spots typical")
        for m, rows in results.items():
            if not rows:
                continue
            r = np.array(rows)
            h = np.quantile(r[:, 0], [0.1, 0.5, 0.9])
            print(f"  {m[0].__name__:6s}{m[1]:6s} {h[0]:+.2f} {h[1]:+.2f} {h[2]:+.2f}   "
                  f"{np.median(r[:, 1]):.2f} {np.quantile(r[:, 1], 0.9):.2f}   "
                  f"{np.median(r[:, 2]):.2f} {np.quantile(r[:, 2], 0.9):.2f}")


if __name__ == "__main__":
    main(sys.argv[1])
