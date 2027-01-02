"""Scoring is outside the Swift process. All percentages use individual observations."""

import os
import subprocess
import tempfile

import numpy as np
from scipy.optimize import minimize
from scipy.spatial.transform import Rotation

from tum import cadence, lens

LEVELS = [0.5, 0.68, 0.95, 0.99, 1.0]
GAPS = [0.15, 0.25, 0.4]
RANGES = [1.5, 2.0, 2.5]
FIT = {"1_xyz", "1_room", "1_desk2", "3_nostructure_notexture_far"}


def rays(seq, feed):
    return lens_rays(lens(seq, feed))


def lens_rays(calibration):
    fx, fy, cx, cy = calibration
    y, x = np.indices((36, 64))
    return np.stack(
        (((x + 0.5) / 64 - cx) / fx, (cy - (y + 0.5) / 36) / fy, -np.ones_like(x)),
        axis=-1,
    ).reshape(-1, 3)


def basis(rec, mono, arrival=False):
    p, q, ok = rec.arrival if arrival else rec.pose
    if mono:
        p, q = rec.align.apply(p - rec.origin), rec.align * q
    return p, q, ok


def cell_id(keys):
    # Signed 16 cm keys with a 20-bit stride per coordinate.
    k = np.asarray(keys, dtype=np.int64).reshape(-1, 3)
    if np.any(abs(k) >= 2**19):
        raise ValueError("unexpected map extent")
    return (k[:, 0] * 2**20 + k[:, 1]) * 2**20 + k[:, 2]


def cells(rec, mono):
    # The same reference lattice for both feeds. Two independent exposure
    # votes, endpoints at least 2 cm inside each face of the cell.
    p, q, ok = basis(rec, mono)
    directions = (
        rays(rec.seq, False) if not hasattr(rec, "directions") else rec.directions
    )
    seen, surface, visible = set(), set(), set()
    for i in rec.witnesses if hasattr(rec, "witnesses") else cadence(rec.times)[::2]:
        if not ok[i]:
            continue
        z = rec.truth[0, i] / 5000.0
        keep = z > 0
        if not keep.any():
            continue
        delta = q[i].apply(directions[keep]) * z[keep, None]
        end = p[i] + delta
        keys = np.floor(end / 0.16)
        core = (abs(end - (keys + 0.5) * 0.16) < 0.06).all(axis=1)
        hits = set(np.unique(cell_id(keys[core])).tolist())
        surface.update(hits & seen)
        seen.update(hits)
        # Approximate observed volume from a fixed subsample of true rays.
        path = p[i] + delta[::16, None, :] * np.linspace(0, 1, 49)[None, :, None]
        visible.update(np.unique(cell_id(np.floor(path / 0.16))).tolist())
    return surface, visible | surface


def run(exe, rec, feed, mono, speed, audit=None):
    env = os.environ.copy()
    if rec.seq == "Private":
        env = {
            "LD_LIBRARY_PATH": env.get("LD_LIBRARY_PATH", ""),
            "SWIFT_BACKTRACE": "disable",
            "TMPDIR": tempfile.gettempdir(),
            "HOME": tempfile.gettempdir(),
        }
    if audit is not None:
        env["REPLAY_TRACE"] = "1"
        if "targets" in audit:
            env["REPLAY_CELLS"] = "1"
        elif rec.seq == "1_desk" and not mono:
            env["REPLAY_CARVE"] = "1"

    with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as trace:
        with subprocess.Popen(
            [exe], stdin=subprocess.PIPE, stdout=log, stderr=trace, env=env
        ) as proc:
            try:
                with proc.stdin:
                    rec.send(proc.stdin, feed, mono, speed)
            except BrokenPipeError:
                pass
            if proc.wait():
                trace.seek(0)
                raise RuntimeError(trace.read()[-3000:])
        log.seek(0)
        trace.seek(0)
        return parse(log, trace, len(rec.indices(feed)), audit)


def cell_vote(row, audit):
    # Filter on the scorer side only. No suspected coordinates sent to Swift.
    tag, x, y, z, *tail = row.split(maxsplit=4)
    cell = (int(x), int(y), int(z))
    code = (cell[0] * 2**20 + cell[1]) * 2**20 + cell[2]
    if tag == b"b":
        audit["blocked"].add(cell)
        audit.setdefault("dissent", set()).add(code)
        audit["votes"].pop(code, None)
        audit["support"].pop(code, None)
        return
    stamp, opens, pixels = tail[0].split(maxsplit=2)
    if int(opens):
        audit["blocked"].discard(cell)
    audit["support"][code] = audit["support"].get(code, 0) + 1
    if audit.get("all_votes") or code in audit["targets"]:
        ids = np.fromstring(pixels, dtype=np.int32, sep=" ")
        audit["votes"].setdefault(code, []).append((float(stamp), int(opens), ids))


def parse(log, trace, n, audit=None):
    meta = {}
    for row in trace:
        if audit is not None and row[:2] in (b"k ", b"r ", b"v ", b"g "):
            tag, *vals = row.decode().split()
            audit.setdefault(tag, []).append(vals)
            continue
        kind, t, index, *terms = row.split()
        if kind != b"s" or len(terms) != 6:
            raise ValueError(row)
        meta[float(t), int(index)] = list(map(float, terms))
    pose = np.full((n, 8), np.nan)
    depth, free = [], []
    refused = ended = False
    track_cells = audit is not None and "targets" in audit
    if track_cells:
        audit.update(blocked=set(), votes={}, support={})
    for row in log:
        if track_cells and row[:2] in (b"c ", b"b "):
            cell_vote(row, audit)
            continue
        kind, *fields = row.split()
        if kind == b"w" and audit is not None:
            audit.setdefault("w", []).append(list(map(float, fields)))
        elif kind == b"p":
            pose[int(fields[0])] = list(map(float, fields[1:]))
        elif kind == b"d":
            i, j, t, z, sigma = fields
            depth.append(
                [int(i), int(j), float(z), float(sigma), *meta[float(t), int(j)]]
            )
        elif kind == b"f":
            free.append(list(map(int, fields)))
        elif kind == b"refused":
            refused = True
        elif kind == b"end" and int(fields[0]) == n:
            ended = True
        else:
            raise ValueError(row)
    if not ended:
        raise ValueError("incomplete replay")
    return (
        pose,
        np.array(depth).reshape(-1, 10),
        np.array(free, dtype=int).reshape(-1, 4),
        refused,
    )


def stretch(mask, t):
    longest = 0.0
    start = None
    for i, bad in enumerate(mask):
        if not bad:
            start = None
        else:
            if start is None or t[i] - t[i - 1] > 0.15:
                start = i
            longest = max(longest, t[i] - t[start])
    return longest


def quantiles(a):
    return np.quantile(a, LEVELS) if len(a) else np.full(5, np.nan)


def measure(rec, flags, ref, result):
    feed, mono, speed = flags
    raw, depth, free, refused = result
    ids = rec.indices(feed)
    time = rec.times[ids]
    lock = np.isfinite(raw[:, 0])
    surface, visible = ref
    freed = set(cell_id(free[:, :3]).tolist())
    spin = set(cell_id(free[free[:, 3] > 0, :3]).tolist())
    stats = {
        "seq": rec.seq,
        "domain": {
            "1": "office",
            "2": "hall",
            "3": "blank",
            "J": "outdoor",
            "P": "phone",
        }[rec.seq[0]],
        "mode": ("feed" if feed else "native")
        + ("-rgb" if mono else "-rgbd")
        + ("-helpers" if speed == "helpers" else "-speed" if speed else "-none"),
        "frames": len(ids),
        "locks": int(lock.sum()),
        "refused": int(refused),
        "free": len(freed),
        "visible": len(visible),
        "opened": len(freed & visible),
        "surface": len(surface),
        "wrong": len(freed & surface),
        "spin_wrong": len(spin & surface),
        "published": len(depth),
        "bitrate": round(rec.bps) if feed else 0,
    }
    for arrival in (False, True):
        p, q, ok = basis(rec, mono, arrival)
        active = lock & ok[ids]
        truth = ids[active]
        err = np.linalg.norm(raw[active, 1:4] - p[truth], axis=1)
        rotation = np.array([])
        if len(err):
            rotation = (
                (Rotation.from_quat(raw[active, 4:]) * q[truth].inv()).magnitude()
                * 180
                / np.pi
            )
        ratio = err / raw[active, 0]
        mask = np.zeros(len(ids), bool)
        mask[active] = ratio > 1
        data = {
            "scored": len(err),
            "over": int(mask.sum()),
            "longest": stretch(mask, time),
            "worst": max(ratio, default=np.nan),
            "p95": quantiles(err)[2] * 100,
            "turn95": quantiles(rotation)[2],
            "turnmax": max(rotation, default=np.nan),
        }
        stats.update({("arrival_" if arrival else "") + k: v for k, v in data.items()})
        if not arrival:
            poses = np.column_stack((err, rotation, ratio))
    if rec.truth is None:
        # Pose-only sequences have no independent depth or cell reference.
        stats["mode"] = stats["mode"].replace("rgbd", "prefix")
        return stats, poses, np.empty((0, 10))
    i, j = depth[:, :2].astype(int).T
    actual = rec.truth[int(feed), ids[i], j] / 5000.0
    k = actual > 0
    z, sigma, gap, near, common, pixel, translation, disagree = depth[k, 2:].T
    directions = (
        rays(rec.seq, feed) if not hasattr(rec, "directions") else rec.directions
    )
    slant = np.linalg.norm(directions[j[k]], axis=1)
    # A relative error in the map multiplies the published reading.
    signed = (z - actual[k]) / z
    samples = np.column_stack(
        (
            signed,
            sigma,
            gap,
            actual[k] * slant,
            common,
            pixel,
            translation,
            disagree,
            near,
            (z - actual[k]) / actual[k],
        )
    )
    if not np.isfinite(samples).all() or np.any(sigma <= 0):
        raise ValueError("invalid stereo output")
    return stats, poses, samples


def share(x, n):
    return 100 * x / n if n else np.nan


def stats(rows):
    first, _, _ = rows[0]
    p = np.concatenate([r[1] for r in rows])
    d = np.concatenate([r[2] for r in rows])
    data = {
        k: sum(r[0][k] for r in rows)
        for k in first
        if k not in ("seq", "mode", "domain", "bitrate")
        and not k.endswith(("p95", "turn95", "worst", "turnmax", "longest"))
    }
    for k in ("longest", "arrival_longest", "arrival_worst"):
        data[k] = max((r[0][k] for r in rows if np.isfinite(r[0][k])), default=np.nan)
    data.update(
        lock_pct=share(data["locks"], data["frames"]),
        over_pct=share(data["over"], len(p)),
        arrival_over_pct=share(data["arrival_over"], data["arrival_scored"]),
        worst=max(p[:, 2], default=np.nan),
        p95_cm=100 * quantiles(p[:, 0])[2],
        turn95_deg=quantiles(p[:, 1])[2],
        turnmax_deg=quantiles(p[:, 1])[-1],
        freed_pct=share(data["opened"], data["visible"]),
        wrong_pct=share(data["wrong"], data["free"]),
        n=len(d),
        one_pct=share((abs(d[:, 0]) <= d[:, 1]).sum(), len(d)),
        two_pct=share((abs(d[:, 0]) <= 2 * d[:, 1]).sum(), len(d)),
        far=int((d[:, 0] > 2 * d[:, 1]).sum()),
    )
    data["verdict"] = (
        "PASS"
        if (
            data["over_pct"] <= 0.3
            and data["arrival_over_pct"] <= 0.3
            and data["one_pct"] >= 68
            and data["two_pct"] >= 95
            and data["surface"]
            and data["wrong"] == 0
            and data["opened"]
            and not data["refused"]
        )
        else "FAIL"
    )
    return data


def split(d):
    for axis, col, edges in [("all", 0, []), ("gap", 2, GAPS), ("range", 3, RANGES)]:
        for i in range(len(edges) + 1):
            part = d[np.searchsorted(edges, d[:, col], side="right") == i]
            a, s = part[:, :2].T
            row = {
                "axis": axis,
                "lo": ([0] + edges)[i],
                "n": len(a),
                "over2": int((abs(a) > 2 * s).sum()),
                "far2": int((a > 2 * s).sum()),
                "one_pct": share((abs(a) <= s).sum(), len(a)),
                "two_pct": share((abs(a) <= 2 * s).sum(), len(a)),
                "abs_rms": 100 * np.sqrt(np.mean(a * a)) if len(a) else np.nan,
                "stated_rms": 100 * np.sqrt(np.mean(s * s)) if len(s) else np.nan,
                "bias": 100 * np.mean(a) if len(a) else np.nan,
                "truth_rms": 100 * np.sqrt(np.mean(part[:, 9] ** 2))
                if len(a)
                else np.nan,
            }
            for label, values in [
                ("abs", abs(a)),
                ("signed", a),
                ("stated", s),
                ("truth_abs", abs(part[:, 9])),
                ("common", part[:, 4]),
                ("pixel", part[:, 5]),
            ]:
                row.update(
                    {
                        label + str(q): 100 * x
                        for q, x in zip([50, 68, 95, 99, "max"], quantiles(values))
                    }
                )
            yield row


def fit(train, test):
    """Quantile regression of absolute error. Hold out entire sequences."""
    if not len(train) or not len(test):
        return []

    def predict(d, beta):
        a, b, c = beta
        return np.sqrt(
            a * a
            + (b / d[:, 2]) ** 2
            + (c * d[:, 5]) ** 2
            + d[:, 6] ** 2
            + d[:, 7] ** 2
        )

    out = []
    for level in (0.68, 0.95, 0.99):

        def objective(beta, level=level):
            delta = abs(train[:, 0]) - predict(train, beta)
            return np.maximum(level * delta, (level - 1) * delta).mean()

        sol = minimize(
            objective, [0.062, 0.005, 1], method="Powell", bounds=[(0, None)] * 3
        )
        if not sol.success:
            raise ValueError(sol.message)
        a, b, c = sol.x
        # A second, gap-only upper envelope retains the same floor and
        # term weights and solves exactly for the missing length on each ray.
        # No coverage or coefficient from the check set enters this calculation.
        base = predict(train, [a, 0, c])
        needed = train[:, 2] * np.sqrt(np.maximum(0, train[:, 0] ** 2 - base**2))
        length = np.quantile(needed, level, method="higher")
        envelope = predict(test, [a, length, c])
        out.append(
            {
                "quantile": level,
                "fit_n": len(train),
                "check_n": len(test),
                "floor": a,
                "fixed_share": a / 0.062,
                "gap_m": b,
                "pixel_share": c,
                "calibrated_gap_m": length,
                "calibrated_check_pct": 100 * np.mean(abs(test[:, 0]) <= envelope),
                "calibrated_far_pct": 100 * np.mean(test[:, 0] > envelope),
                "train_pct": 100 * np.mean(abs(train[:, 0]) <= predict(train, sol.x)),
                "check_pct": 100 * np.mean(abs(test[:, 0]) <= predict(test, sol.x)),
                "check_far_pct": 100 * np.mean(test[:, 0] > predict(test, sol.x)),
            }
        )
    return out
