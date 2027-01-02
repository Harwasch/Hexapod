"""Scorer side only. No reference or control result can enter the replay."""

import copy

import cv2
import numpy as np

import score
import tum
from optics import crop, keyview, motion


def coverage(rec):
    """Count witnessed surfaces on the feed grid and report blind area separately."""
    ids = rec.sample
    p, q, ok = rec.pose
    private = hasattr(rec, "directions")
    k = rec.scan_k if private else tum.CAMERAS[rec.seq[0]]
    dirs = rec.directions if private else score.rays(rec.seq, True)
    keys = []
    for key in rec.keys[False]:
        pos, rot, _, z = keyview(key)
        clean = (
            z
            if private
            else tum.filter_depth(np.rint(z * 5000).astype(np.uint16)) / 5000
        )
        if clean.any():
            keys.append((pos, rot.as_matrix(), clean))
    result = []
    for i in ids:
        z = rec.truth[1, i] / 5000.0
        keep = (z > 0) & ok[i]
        if not keep.any():
            result.append((0.0, 0.0))
            continue
        ray = q[i].apply(dirs[keep]) * z[keep, None]
        xyz = p[i] + ray
        unit = ray / np.linalg.norm(ray, axis=1, keepdims=True)
        hit = np.zeros(len(xyz), bool)
        for origin, mat, clean in keys:
            if np.linalg.norm(origin - p[i]) > (6 if private else 4):
                continue
            delta = xyz - origin
            local = delta @ mat
            proj = local[:, :2] / np.maximum(0.1, local[:, 2:]) * k[:2] + k[2:4]
            x, y = np.rint(proj).astype(int).T
            valid = (
                (x >= 0)
                & (x < 640)
                & (y >= 0)
                & (y < 480)
                & (local[:, 2] > (0.25 if private else 0.7))
            )
            if not valid.any():
                continue
            similar = (delta * unit).sum(1) >= np.cos(np.pi / 6) * np.linalg.norm(
                delta, axis=1
            )
            measured = clean[y[valid], x[valid]]
            hit[valid] |= similar[valid] & (
                abs(local[valid, 2] - measured) <= 0.05 * measured
            )
        result.append((hit.sum() / len(z), keep.mean()))
    return np.asarray(result)


def causes(locks, covered, valid, fast, weak, reasons):
    last = np.where(locks)[0]
    final = last[-1] if len(last) else len(locks)
    # The first loss retains its immediate cause. E requires a subsequent
    # covered, sharp opportunity without any later recovery.
    for i, locked in enumerate(locks):
        if locked:
            yield "lock"
        elif valid[i] < 0.20:
            yield "unknown"
        elif covered[i] < 0.20:
            yield "a"
        elif fast[i]:
            yield "b"
        elif i > final + 1:
            yield "e"
        elif weak[i] and reasons[i] in ("no-supported-fit", "scan-refused"):
            yield "c"
        else:
            yield "d"


ORIGINS = ("unknown_source", "phone_scan", "later_map", "carried_flow", "relative_only")


def frames(rec, overlap, out, trace):
    raw, _, _, refused = out
    ids = rec.sample
    p, q, ok = rec.pose
    t = rec.times[ids]
    speed, rate = motion(t, p[ids], q[ids])
    delta = np.diff(t)
    valid = ok[ids][1:] & ok[ids][:-1] & (delta < 0.15)
    speed = np.r_[np.nan, np.where(valid, speed, np.nan)]
    turn = np.r_[np.nan, np.where(valid, rate * delta, np.nan)]
    rate = np.r_[np.nan, np.where(valid, rate, np.nan)]
    lap = np.array([cv2.Laplacian(im, cv2.CV_32F).var() for im in rec.feed])
    lock = np.isfinite(raw[:, 0])
    n = len(lock)
    corners = np.zeros(n, int)
    matches = np.zeros(n, int)
    reasons = ["scan-refused"] * n
    supports = np.zeros(n, int)
    inliers = np.zeros(n, int)
    match_area = np.zeros(n)
    fit_area = np.zeros(n)
    source = [ORIGINS[0]] * n
    fits = {
        float(stamp): (int(count), int(area), int(origin))
        for stamp, count, area, origin in trace.get("g", [])
    }
    if not refused:
        if len(trace["r"]) != n or len(trace["v"]) != n:
            raise ValueError("missing tracker events")
        for i, ((stamp, c, m, *area), v) in enumerate(
            zip(trace["r"], trace["v"], strict=True)
        ):
            if abs(float(stamp) - t[i] - tum.LAG) > 1e-6:
                raise ValueError("time mismatch")
            corners[i] = int(c)
            matches[i] = int(m)
            if area:
                match_area[i] = int(area[0]) * 100 / 48
            count, bins, origin = fits.get(float(stamp), (0, 0, 0))
            inliers[i], fit_area[i] = count, bins * 100 / 48
            if lock[i] and v[0] == "candidate":
                source[i] = ORIGINS[origin]
            reasons[i] = "post-fit" if v[0] == "candidate" and not lock[i] else v[0]
            if len(v) > 1:
                supports[i] = int(v[1])
    lifted = [int(k[0]) for k in trace.get("k", [])]
    reason = list(
        causes(
            lock,
            *overlap.T,
            (lap < 50) | (turn > 6),
            (matches < 14) | (corners < 20),
            reasons,
        )
    )
    for i, j in enumerate(ids):
        yield {
            "i": i,
            "t": t[i],
            "lock": int(lock[i]),
            "error": np.linalg.norm(raw[i, 1:4] - p[j]) if ok[j] else np.nan,
            "limit": raw[i, 0],
            "covered": overlap[i, 0],
            "observed": overlap[i, 1],
            "cause": reason[i],
            "check": reasons[i],
            "speed": speed[i],
            "turn": turn[i],
            "rate": rate[i],
            "lap": lap[i],
            "corners": corners[i],
            "pairs": matches[i],
            "support": supports[i],
            "inliers": inliers[i],
            "match_area_pct": match_area[i],
            "inlier_area_pct": fit_area[i],
            "origin": source[i],
            "lifted": sum(lifted),
            "accepted_keys": sum(v >= 12 for v in lifted),
            "keys": len(lifted),
        }


def desk(rec, surface, out, trace):
    free = out[2]
    keys = {
        tuple(row[:3])
        for row in free
        if row[3] and score.cell_id(row[:3])[0] in surface
    }
    p, q, ok = rec.pose
    dirs = score.rays(rec.seq, False)
    samples = {k: [] for k in keys}
    for i in rec.sample[::2]:
        if not ok[i]:
            continue
        z = rec.truth[0, i] / 5000.0
        xyz = p[i] + q[i].apply(dirs) * z[:, None]
        for k in keys:
            core = np.max(abs(xyz - (np.array(k) + 0.5) * 0.16), axis=1) < 0.06
            samples[k].extend(xyz[core & (z > 0)])
    spin = {np.frombuffer(k, "<f8", 1)[0]: keyview(k) for k in rec.keys[False]}
    fx, fy, cx, cy, *_ = tum.CAMERAS["1"]
    for key in sorted(keys):
        pts = np.stack(samples[key])
        c = (np.array(key) + 0.5) * 0.16
        interior = 0.08 - np.max(abs(pts - c), axis=1)
        votes = [w for w in trace["w"] if tuple(w[:3]) == key]
        if not votes:
            raise ValueError("missing original free witness")
        for _, _, _, time, x, y, z, clear in votes:
            pos, q0, _, d = spin[time]
            unit = q0.apply([(x - cx) / fx, (y - cy) / fy, 1.0])
            unit /= np.linalg.norm(unit)
            delta = pts - pos
            along = delta @ unit
            miss = np.linalg.norm(delta - along[:, None] * unit, axis=1)
            proj = q0.inv().apply(delta)
            uv = np.rint(
                proj[:, :2] / np.maximum(proj[:, 2:], 0.01) * [fx, fy] + [cx, cy]
            ).astype(int)
            u, v = uv.T
            in_view = (u >= 0) & (v >= 0) & (u < 640) & (v < 480) & (proj[:, 2] > 0)
            dz = d[v[in_view], u[in_view]]
            diff = dz - proj[in_view, 2]
            yield {
                "cell": "/".join(map(str, key)),
                "n": len(pts),
                "max_inside_cm": 100 * max(interior),
                "t": time,
                "x": int(x),
                "y": int(y),
                "z": z,
                "past_cm": 100 * (clear - np.median(along)),
                "miss_cm": 100 * min(miss),
                "absent": sum(dz == 0),
                "nearer": sum((dz > 0) & (diff < -0.05)),
                "same": sum(abs(diff) <= 0.05),
                "farther": sum(diff > 0.05),
                "outside": sum(~in_view),
            }


def ablation(rec, exe):
    # Same launch, telemetry schedule, source pixels, test window and ref.
    full = np.stack(
        [cv2.resize(a, (480, 360), interpolation=cv2.INTER_AREA) for a in rec.raw]
    )
    small = np.stack([crop(a) for a in rec.raw])
    for name, images, sample, feed in [
        ("native", rec.raw, False, False),
        ("size", full, False, False),
        ("crop", small, False, True),
        ("10Hz", small[rec.sample], True, True),
        ("codec", rec.feed, True, True),
    ]:
        r = copy.copy(rec)
        if feed:
            r.feed = images
        else:
            r.raw = images
        if not sample:
            r.sample = np.arange(len(rec.times))
        for packet in (True, False, "helpers"):
            result = score.run(exe, r, feed, False, packet)
            lock = np.isfinite(result[0][:, 0])
            common = lock if sample else lock[rec.sample]
            yield {
                "stage": name,
                "packet": packet,
                "frames": len(lock),
                "lock": sum(lock),
                "common": len(common),
                "common_lock": sum(common),
            }


def opportunities(rec, losses, correct):
    """Offline-correct subset. Reference poses are used only in the scorer."""
    from faults import quant

    indices = np.flatnonzero(correct)
    placed = [losses[i] for i in indices if losses[i]["lock"]]
    missed = [i for i in indices if not losses[i]["lock"]]
    dist = []
    angle = []
    if missed:
        keys = [keyview(k) for k in rec.keys[False]]
        centers = np.array([k[0] for k in keys])
        p, q, _ = rec.pose
        for i in missed:
            j = rec.sample[i]
            d = np.linalg.norm(centers - p[j], axis=1)
            key = d.argmin()
            dist.append(d[key])
            angle.append(np.degrees((keys[key][1].inv() * q[j] * tum.FLIP).magnitude()))
    stats = {
        key: quant([losses[i][field] for i in missed])
        for key, field in (
            ("features", "corners"),
            ("matches", "pairs"),
            ("inliers", "inliers"),
            ("match_area_pct", "match_area_pct"),
            ("inlier_area_pct", "inlier_area_pct"),
            ("laplacian_variance", "lap"),
        )
    }
    stats.update(
        nearest_cm=quant(dist, 100),
        view_deg=quant(angle),
        brightness=quant([rec.feed[i].mean() for i in missed]),
    )
    return {
        "correct": len(indices),
        "placed": len(placed),
        "within": sum(int(x["error"] <= x["limit"]) for x in placed),
        "missed": len(missed),
        "miss": stats,
        "source": {name: sum(x["origin"] == name for x in placed) for name in ORIGINS},
    }
