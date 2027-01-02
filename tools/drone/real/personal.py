"""Private replay preparation. Only the inherited recording protocol reaches Swift."""

from collections import Counter

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import capture
import diagnosis
import phone
import score
import tum

SURFACES = ("other", "floor", "wall", "thin")
TIME = 1.0


def surfaces(z, calibration, rot, level):
    """Fit z=a*x+b*y+c in 3x3 by least squares, then convert slopes to a 3-D normal."""
    h, w = z.shape
    fx, fy, cx, cy = calibration * [w, h, w, h]
    y, x = np.indices(z.shape, dtype="f")
    dx = cv2.filter2D(z, -1, np.tile(np.array([-1, 0, 1], "f") / 6, (3, 1)))
    dy = cv2.filter2D(z, -1, np.tile(np.array([-1, 0, 1], "f")[:, None] / 6, (1, 3)))
    # Tangents of the backprojected surface in the ARKit camera basis.
    rays = np.stack(
        ((x + 0.5 - cx) / fx, (cy - y - 0.5) / fy, -np.ones_like(z)), axis=-1
    )
    a = dx[:, :, None] * rays
    b = dy[:, :, None] * rays
    a[:, :, 0] += z / fx
    b[:, :, 1] -= z / fy
    n = np.cross(a, b)
    up = rot.as_matrix()[1]
    vertical = abs(n @ up) / np.maximum(1e-12, np.linalg.norm(n, axis=2))
    result = np.zeros(z.shape, "u1")
    result[vertical < 0.26] = 2
    result[
        (vertical > 0.94)
        & (z * (rays @ up) < -0.25)
        & ((level + z * (rays @ up)) < 0.18)
    ] = 1
    # A supported core with farther background on opposed sides within 15 cm.
    # Unknown neighbours do not establish a foreground object.
    for axis, f in enumerate((fy, fx)):
        pad = min(14, z.shape[axis] // 2 - 1)
        for r in range(2, pad + 1):
            narrow = 2 * r * z / f <= 0.15
            valid = (np.roll(z, r, axis) > z + 0.10) & (np.roll(z, -r, axis) > z + 0.10)
            valid.swapaxes(0, axis)[:r] = False
            valid.swapaxes(0, axis)[-r:] = False
            result[valid & narrow] = 3
    clean = capture.screened(z)
    result[clean == 0] = 0
    return clean, result


def flatten(frame):
    h, w = frame.shape
    x = np.minimum(((np.arange(64) + 0.5) * w / 64).astype(int), w - 1)
    y = np.minimum(((np.arange(36) + 0.5) * h / 36).astype(int), h - 1)
    return frame[np.ix_(y, x)].ravel()


def scan_view(image, method=cv2.INTER_AREA):
    return np.pad(
        cv2.resize(image, (640, 360), interpolation=method), ((60, 60), (0, 0))
    )


def packet(time, p, q, valid, at, launch):
    def interpolator(_, stamp):
        return capture.trajectory(time, p, q, valid, stamp)

    helpers = phone.packets(None, at, launch, interpolator)
    tick = helpers[:, 0] - 0.04
    now, rot, ok = interpolator(None, tick)
    prev, _, good = interpolator(None, tick - 0.1)
    f = rot.apply([0, 0, -1])
    yaw = np.arctan2(-f[:, 0], -f[:, 2])
    vel = Rotation.from_euler("y", -yaw[:, None]).apply(np.round((now - prev) * 10, 1))
    vel[~(ok & good)] = np.nan
    return helpers, np.column_stack((helpers[:, 0], vel))


def set_lens(rec, lens):
    rec.flight = lens
    rec.directions = score.lens_rays(lens)
    rec.phone = lens.copy()
    rec.phone[1] *= 0.75
    rec.phone[3] = rec.phone[3] * 0.75 + 0.125
    rec.scan_k = rec.phone * [640, 480, 640, 480] - [0, 0, 0.5, 0.5]


def key(t, p, q, image, z):
    return (
        tum.doubles(t, *p, *q.as_quat()) + image.tobytes() + z.astype("<f4").tobytes()
    )


def split(t, rows, ok, whole):
    # The app can save raw depth at 5 Hz beside a 15 Hz movie. Choose
    # complete packets near the planned scan instants for *both* scans.
    # Never interpolate range or borrow depth across a split.
    plan, test = phone.split(t, whole)
    valid = np.flatnonzero(ok)
    complete = np.array([i for i in valid if rows[i].get("depth")], int)
    choices = []
    for i in plan:
        for candidates in (complete, valid):
            if not len(candidates):
                continue
            j = candidates[np.argmin(abs(t[candidates] - t[i]))]
            if abs(t[j] - t[i]) <= 0.12 and (whole or t[j] < 3):
                choices.append(j)
                break
    scan = np.unique(np.array(choices, int))
    capture.check(len(scan) > 0)
    near = t[scan[tum.nearest(t[scan], t[test])]]
    return scan, test[abs(t[test] - near) >= 0.25 - 1e-9]


class Input:
    def __init__(self, root, poses):
        rows, k, p, q, valid = capture.records(root)
        self.root = root
        self.rows = rows
        self.t = np.array([r["timestamp"] + TIME for r in rows])
        prefix, _ = split(self.t, rows, valid, False)
        capture.check(len(prefix) > 0)
        a = prefix[0]
        turn = capture.upright(q[a])
        # Freeze the camera model on the scan. The same 90-degree change
        # of basis applies to the sensor and to any refined camera poses.
        self.crop = capture.Crop(
            k, rows[0]["imageWidth"], rows[0]["imageHeight"], turn, anchor=a
        )
        twist = Rotation.from_euler("z", turn * 90, degrees=True)
        self.ar = (p - p[a], q * twist, valid)
        self.ref = self.ar
        if poses is not None:
            rp, rq, good = capture.refined(poses, len(rows))
            both = prefix[good[prefix]]
            if not len(both):
                # A sparse reconstruction can miss every planned key.
                # Only the reserved prefix may establish the common gauge.
                both = np.flatnonzero(good & valid & (self.t < 3))
            capture.check(len(both) > 0)
            j = both[0]
            align = q[j] * rq[j].inv()
            self.ref = (align.apply(rp - rp[j]) + p[j] - p[a], align * rq * twist, good)
        self.frames, _ = capture.video(root / "rgb.mov", rows, self.crop)

    def range_image(self, i):
        z = capture.depth(self.root, self.rows[i])
        if z is None:
            return np.zeros((81, 144), "f")
        w = (
            min(z.shape[1], int(z.shape[0] * 16 / 9))
            if self.crop.turn % 2 == 0
            else min(z.shape[0], int(z.shape[1] * 16 / 9))
        )
        h = round(w * 9 / 16)
        return self.crop.apply(z, i, (w, h), nearest=True)


class Run(tum.Recording):
    seq = "Private"
    pitch = 0.0

    def intrinsics(self, feed):
        return self.flight, self.phone

    def __init__(self, source, whole):
        t = source.t
        p, q, ok = source.ar
        scan, test = split(t, source.rows, ok, whole)
        capture.check(len(test) > 0)
        ids = test[np.unique(tum.cadence(t[test]))]
        capture.check(
            len(scan) > 0 and len(ids) > 0 and len(np.unique(ids)) == len(ids)
        )
        set_lens(self, source.crop.lens)
        self.times = t[ids]
        self.sample = np.arange(len(ids))
        self.align = Rotation.identity()
        self.origin = np.zeros(3)
        images = [scan_view(source.frames[i]) for i in scan]
        fx, fy, cx, cy = self.scan_k
        k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])
        self.partners = []
        sparse = phone.metric_keys(
            images,
            k,
            t[scan],
            p[scan],
            q[scan],
            measured=True,
            provenance=self.partners,
        )
        self.keys = {
            True: [
                key(t[scan[j]], pos, rot, images[j], d) for j, pos, rot, d in sparse
            ],
            False: [],
        }
        self.sensor = []
        for j, i in enumerate(scan):
            self.sensor.append(source.range_image(i))
            z = scan_view(capture.screened(self.sensor[-1]), cv2.INTER_NEAREST_EXACT)
            self.keys[False].append(key(t[i], p[i], q[i], images[j], z))
        self.feed, self.bps = tum.codec(np.stack([source.frames[i] for i in ids]))
        self.helpers, self.speed = packet(
            t, p, q, ok, self.times + tum.LAG, p[scan[-1], 1]
        )
        self.phone_pose = tuple(a[ids] for a in source.ar)
        self.phone_arrival = capture.trajectory(t, *source.ar, self.times + tum.LAG)
        self.refined = source.ar is not source.ref
        self.pose = tuple(a[ids] for a in source.ref)
        self.arrival = capture.trajectory(t, *source.ref, self.times + tum.LAG)
        self.labels = np.zeros((len(ids), 2304), "u1")
        grid = np.zeros_like(self.labels, dtype=np.uint16)
        # Estimate a low horizontal support level from the scan only.
        lows = []
        for blob, i in zip(self.keys[False], scan, strict=True):
            d = np.frombuffer(blob, "<f4", offset=64 + 640 * 480).reshape(480, 640)[
                60:420
            ]
            z = flatten(d)
            if (z > 0).any():
                heights = p[i, 1] + z * (self.directions @ q[i].as_matrix()[1])
                lows.append(np.quantile(heights[z > 0], 0.03))
        floor = min(lows, default=0)
        for j, i in enumerate(ids):
            z = source.range_image(i)
            depth, category = surfaces(
                z, self.flight, self.pose[1][j], self.pose[0][j, 1] - floor
            )
            grid[j] = np.rint(flatten(depth) * 5000)
            self.labels[j] = flatten(category)
        self.truth = np.broadcast_to(grid, (2, *grid.shape))
        self.all_depth = np.flatnonzero(grid.any(axis=1))
        self.luma = np.stack([flatten(source.frames[i]) for i in ids])
        self.witnesses = np.flatnonzero(grid.any(axis=1) & self.pose[2])


def geometry(rec):
    surface, visible = score.cells(rec, False)
    seen = set()
    thin = set()
    p, q, ok = rec.pose
    residual = []
    for index, j in enumerate(rec.witnesses):
        if not ok[j]:
            continue
        z = rec.truth[1, j] / 5000.0
        keep = z > 0
        if not keep.any():
            continue
        xyz = p[j] + q[j].apply(rec.directions[keep]) * z[keep, None]
        k = np.floor(xyz / 0.16)
        inside = (abs(xyz - (k + 0.5) * 0.16) < 0.06).all(1) & (
            rec.labels[j, keep] == 3
        )
        hits = set(score.cell_id(k[inside]).tolist())
        thin.update(hits & seen)
        seen.update(hits)
        if index + 1 >= len(rec.witnesses):
            continue
        nxt = rec.witnesses[index + 1]
        if rec.times[nxt] - rec.times[j] > 0.3 or not ok[j : nxt + 1].all():
            continue
        local = q[nxt].inv().apply(xyz - p[nxt])
        f = rec.flight
        u, v = (
            np.floor(
                (
                    local[:, :2] * [1, -1] / np.maximum(0.01, -local[:, 2:]) * f[:2]
                    + f[2:]
                )
                * [64, 36]
            )
            .astype(int)
            .T
        )
        good = (u >= 0) & (v >= 0) & (u < 64) & (v < 36) & (local[:, 2] < -0.25)
        actual = rec.truth[1, nxt, v[good] * 64 + u[good]] / 5000
        residual.extend(abs(local[good, 2] + actual)[actual > 0])
    return (surface, visible), thin, np.asarray(residual)


def relative(raw, pose, t):
    p, q, ok = pose
    settled = ok & np.isfinite(raw[:, 0])
    errors = []
    for i in np.where(settled)[0]:
        j = np.searchsorted(t, t[i] + 0.95)
        if (
            j >= len(t)
            or t[j] - t[i] > 1.05
            or not settled[j]
            or not ok[i : j + 1].all()
            or np.diff(t[i : j + 1]).max() > 0.15
        ):
            continue
        truth = q[i].inv().apply(p[j] - p[i])
        measured = Rotation.from_quat(raw[i, 4:]).inv().apply(raw[j, 1:4] - raw[i, 1:4])
        errors.append(np.linalg.norm(measured - truth))
    return np.asarray(errors)


def pct(a, n):
    return round(score.share(a, n), 2) if n else None


def quant(a, factor=100):
    return [round(float(x) * factor, 3) for x in score.quantiles(a)] if len(a) else []


def distances(data, labels):
    rows = {}

    def add(label, part):
        a, s = part[:, :2].T
        rows[label] = {
            "count": len(a),
            "absolute_pct": quant(abs(a)),
            "signed_pct": quant(a),
            "stated_pct": quant(s),
            "far_count": int((a > 2 * s).sum()),
            "one_pct": pct((abs(a) <= s).sum(), len(a)),
            "two_pct": pct((abs(a) <= 2 * s).sum(), len(a)),
        }

    add("all", data)
    for name, col, edges, names in [
        ("gap_cm", 2, score.GAPS, ["under15", "15_25", "25_40", "over40"]),
        ("range_cm", 3, score.RANGES, ["under150", "150_200", "200_250", "over250"]),
    ]:
        for j, band in enumerate(names):
            add(
                name + "_" + band,
                data[np.searchsorted(edges, data[:, col], side="right") == j],
            )
    for j, name in enumerate(SURFACES):
        add(name, data[labels == j])
    return rows


def measure(rec, flags, out, trace, ref, thin, overlap, offline):
    result = score.measure(rec, flags, ref, out)
    info, positions, samples = result
    totals = score.stats([result])
    raw, depth, free, _ = out
    i, j = depth[:, :2].astype(int).T
    selected = rec.truth[1, i, j] > 0
    labels = np.where(rec.pose[2][i[selected]], rec.labels[i[selected], j[selected]], 0)
    locked = np.isfinite(raw[:, 0])
    covered = overlap[:, 0] >= 0.20
    losses = list(diagnosis.frames(rec, overlap, out, trace))
    cause = Counter(x["cause"] for x in losses)
    refused = Counter(x["check"] for x in losses if not x["lock"])
    capture.check(sum(cause.values()) == len(raw))
    freed = set(score.cell_id(free[:, :3]))
    short = relative(raw, rec.pose, rec.times)
    numbers = {
        k: info[k]
        for k in (
            "frames",
            "locks",
            "scored",
            "over",
            "arrival_scored",
            "arrival_over",
            "wrong",
            "spin_wrong",
            "free",
            "surface",
            "visible",
            "opened",
            "published",
        )
    }
    longest = current = 0
    for idx, row in enumerate(losses):
        if idx and rec.times[idx] - rec.times[idx - 1] > 0.15:
            current = 0
        current = current + 1 if row["error"] > row["limit"] else 0
        longest = max(current, longest)
    numbers.update(
        longest_over_count=longest,
        covered_lock_pct=pct(int(sum(locked & covered)), int(sum(covered))),
        arrival_over_pct=pct(info["arrival_over"], info["arrival_scored"]),
        solid_wrong_pct=pct(info["wrong"], info["surface"]),
        covered=int(covered.sum()),
        covered_lock=int(sum(locked & covered)),
        lock_pct=pct(sum(locked), len(raw)),
        over_pct=pct(info["over"], len(positions)),
        worst_limit_pct=round(info["worst"] * 100, 2) if len(positions) else None,
        position_cm=quant(positions[:, 0]),
        turn_deg=quant(positions[:, 1], 1),
        short_count=len(short),
        short_cm=quant(short),
        thin=len(thin),
        thin_wrong=len(thin & freed),
        thin_wrong_pct=pct(len(thin & freed), len(thin)),
        wrong_pct=pct(info["wrong"], info["free"]),
        opened_pct=pct(info["opened"], info["visible"]),
        extra_offline=int(sum(offline & ~locked)),
        causes=dict(cause),
        checks=dict(refused),
        distance=distances(samples, labels),
        passed=int(totals["verdict"] == "PASS"),
    )
    return numbers, losses
