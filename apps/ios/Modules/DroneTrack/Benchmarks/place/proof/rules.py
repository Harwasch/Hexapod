"""Causal comparisons. These functions have no access to truth or coverage."""

from itertools import combinations, product

import numpy as np
from scipy.spatial.transform import Rotation as R

BASELINES = ((0.09, 0.01), (0.24, 0.04), (0.49, 0.08))
RATIOS = (1.25, 1.5, 2.0)
GRID = list(product((2, 3, 4), range(3), RATIOS))
WINDOW = 1.6


def orientations(pose):
    q = pose[:, 3:7].copy()
    q[~np.isfinite(q).all(axis=1)] = [0, 0, 0, 1]
    return R.from_quat(q)


def motion(t, packet):
    # In the replay a packet is stamped 40 ms after its sample. Constant
    # yaw zero cancels. Do not undo any injected biases with truth.
    tick = packet[:, 0] - 0.04
    offset = np.abs(t - tick)
    valid = np.isfinite(packet).all(axis=1) & (offset <= 0.061)
    v = np.nan_to_num(packet[:, 1:4])
    pitch, yaw, roll, g = np.nan_to_num(packet[:, 5:9]).T
    body = R.from_euler("YXZ", np.c_[-yaw, pitch, roll])
    camera = body * R.from_euler("x", g[:, None])
    speed = np.linalg.norm(v, axis=1)
    # Vector triangle inequality. Body pitch, scale, bias and rounding.
    noise = np.sqrt(3) * 0.05 + 0.016
    upper = (speed + noise) / 0.97
    velocity_error = noise + (0.03 + 0.01) * upper
    x = np.cumsum(0.1 * body.apply(v), axis=0)
    length = np.cumsum(0.1 * upper)
    cost = np.cumsum(0.1 * velocity_error)
    # Speed at an endpoint differs from the previous 100ms average by
    # <= acceleration * 50ms. Bound the rest of the exposure offset too.
    tail = offset * (upper + 3.2 * (0.05 + offset / 2))
    good = valid[1:] & valid[:-1] & (np.abs(np.diff(tick) - 0.1) < 1e-5)
    group = np.r_[0, np.cumsum(~good)]
    i, j = np.where((t[:, None] > t[None, :]) & (t[:, None] - t[None, :] <= WINDOW))
    i, j = i[group[i] == group[j]], j[group[i] == group[j]]
    dt = tick[i] - tick[j]
    drift = 0.0008 * dt
    turn = 0.038 + drift + 2.5 * (offset[i] + offset[j])
    pos = (
        cost[i]
        - cost[j]
        + tail[i]
        + tail[j]
        + (0.019 + drift + 2.5 * offset[j]) * (length[i] - length[j])
    )
    delta = camera[j].inv().apply(x[i] - x[j])
    return i, j, delta, camera[j].inv() * camera[i], pos, turn


def residual(pose, m):
    i, j, dp, dq, _eps, _angle = m
    r = orientations(pose)
    shift = r[j].inv().apply(pose[i, :3] - pose[j, :3])
    return np.linalg.norm(shift - dp, axis=1), (
        dq.inv() * r[j].inv() * r[i]
    ).magnitude()


def edges(t, proposal, m):
    i, j, dp, _, eps, angle = m
    shift, turn = residual(proposal, m)
    ok = (shift <= eps) & (turn <= angle)
    # The minimum baseline is AFTER uncertainty. A moving distraction in
    # front of a stationary camera cannot supply this displacement.
    baseline = np.linalg.norm(dp, axis=1) - eps
    # Consecutive exposures, even between the longer-baseline anchors,
    # must agree with the packets. A stale/missing tick breaks the chain.
    adj = np.zeros(len(t), bool)
    adj[i[ok & (i == j + 1) & (t[i] - t[j] <= 0.15)]] = True
    broken = np.cumsum(~adj)
    ok &= broken[i] == broken[j]
    for time, metres in BASELINES:
        use = ok & (baseline >= metres) & (t[i] - t[j] >= time)
        graph = [set() for _ in t]
        for a, b in zip(i[use], j[use]):
            graph[a].add(b)
        yield graph


def agreement(t, graph, eligible, n):
    # Require the full clique, including first to last. Report shortest
    # accepted span, with no use of future pictures or carried fixes.
    span = np.full(len(t), np.nan)
    for i in np.flatnonzero(eligible):
        prev = sorted((j for j in graph[i] if eligible[j]), reverse=True)
        for indices in combinations(prev, n - 1):
            if eligible[indices[-1] : i + 1].all() and all(
                b in graph[a] for a, b in combinations(indices, 2)
            ):
                dt = t[i] - t[indices[-1]]
                span[i] = np.fmin(span[i], dt)
    return span


def unique(proposal, w):
    delta = np.linalg.norm(proposal[:, :3] - w[:, :3], axis=1)
    angle = (orientations(proposal).inv() * orientations(w)).magnitude()
    # Keep the measured fit-to-fit discrepancy and independent spread.
    # Ratios are best / rival. A missing witness can never pass.
    valid = (delta < 0.08) & (angle < np.deg2rad(4)) & (w[:, 11] >= 2)
    ratio = np.where(valid, w[:, 9] / np.maximum(1, w[:, 10]), 0)
    return ratio, delta + w[:, 7], angle + w[:, 8]


def evaluate(t, m, p, w, mode):
    finite = np.isfinite(p[:, 0])
    single = np.where(finite, 0.0, np.nan)
    if mode != "attack":
        yield mode, single, p[:, 7], np.full(len(t), np.inf)
    graphs = list(edges(t, p, m))
    if mode == "full":
        for b, g in enumerate(graphs):
            yield (
                f"motion-{b}",
                agreement(t, g, finite, 2),
                p[:, 7],
                np.full(len(t), np.inf),
            )
        return
    ratio, limit, turn = unique(p, w)
    for r in RATIOS:
        yield f"image-{r}", np.where(ratio >= r, 0.0, np.nan), limit, turn
    for n, b, r in GRID:
        yield f"{n}-{b}-{r}", agreement(t, graphs[b], ratio >= r, n), limit, turn
