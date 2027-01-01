"""Independent optics, motion and offline registration checks. Run through compile."""

import errno
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import build
import fetch
import tum

ROOT = tum.TUM.parents[1]
OUT = build.OUT / "audit"
SHAPE = (480, 270)


def crop(image, method=cv2.INTER_AREA):
    return cv2.resize(image[60:420], SHAPE, interpolation=method)


def keyview(key):
    vals = np.frombuffer(key, "<f8", 8)
    a = np.frombuffer(key, "u1", 640 * 480, 64).reshape(480, 640)
    z = np.frombuffer(key, "<f4", offset=64 + 640 * 480).reshape(480, 640)
    return vals[1:4], Rotation.from_quat(vals[4:]) * tum.FLIP, a, z


def colmap(rec):
    # Named pipe inside the normal isolated mount. No files containing pictures.
    mount = ROOT / "jail-out" / Path(__file__).resolve().parents[3].name
    with tempfile.TemporaryDirectory(dir=mount) as tmp, tempfile.TemporaryFile() as log:
        fifo = Path(tmp) / "input"
        os.mkfifo(fifo)
        cmd = [
            ROOT / "bin/jail",
            "env",
            "OMP_NUM_THREADS=1",
            "OPENBLAS_NUM_THREADS=1",
            "/usr/bin/python3",
            "-I",
            "/repo/tools/drone/real/colmap_worker.py",
            "/out/" + fifo.parent.name + "/input",
        ]
        with subprocess.Popen(cmd, stdout=log, stderr=log) as proc:
            try:
                while proc.poll() is None:
                    try:
                        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                        break
                    except OSError as err:
                        if err.errno != errno.ENXIO:
                            raise
                        time.sleep(0.1)
                else:
                    raise BrokenPipeError()
                os.set_blocking(fd, True)
                with os.fdopen(fd, "wb") as out:
                    out.write(
                        np.array([len(rec.keys[False]), len(rec.feed)], "<i4").tobytes()
                    )
                    out.write(
                        tum.doubles(*(tum.lens(rec.seq, True) * [480, 270, 480, 270]))
                    )
                    for key in rec.keys[False]:
                        p, q, im, z = keyview(key)
                        out.write(np.c_[q.as_matrix(), p].astype("<f8").tobytes())
                        out.write(crop(im).tobytes())
                        out.write(crop(z, cv2.INTER_NEAREST_EXACT).tobytes())
                    for frame in rec.feed:
                        out.write(frame)
            except BrokenPipeError:
                pass
            if proc.wait():
                log.seek(0)
                raise RuntimeError(log.read()[-2000:])
        log.seek(0)
        rows = []
        for row in log:
            if not row.startswith(b"pose "):
                continue
            _, i, m, n, *pose = row.split()
            if int(i) != len(rows):
                raise ValueError("frame order")
            j = rec.sample[int(i)]
            p, q, ok = rec.pose
            e = r = np.nan
            if float(n) and ok[j]:
                mat = np.array(pose, float).reshape(3, 4)
                e = np.linalg.norm(mat[:, 3] - p[j])
                r = np.degrees(
                    (
                        Rotation.from_matrix(mat[:, :3]).inv() * q[j] * tum.FLIP
                    ).magnitude()
                )
            rows.append(
                {
                    "i": int(i),
                    "matched": int(float(m)),
                    "inliers": int(float(n)),
                    "metres": e,
                    "degrees": r,
                }
            )
        if len(rows) != len(rec.feed):
            raise ValueError("incomplete comparison")
        build.dump(OUT / (rec.seq + "-colmap.csv"), rows)
        print(
            rec.seq,
            "registered",
            sum(x["inliers"] > 0 for x in rows),
            "correct",
            sum(x["metres"] <= 0.2 and x["degrees"] <= 5 for x in rows),
            flush=True,
        )


def motion(t, p, q):
    dt = np.diff(t)
    return np.linalg.norm(np.diff(p, axis=0), axis=1) / dt, np.degrees(
        (q[:-1].inv() * q[1:]).magnitude()
    ) / dt


def descriptors(images, t, p, q, ok):
    orb = cv2.ORB_create(nfeatures=800)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    speed, turn = motion(t, p, q)
    previous = None
    for i, im in enumerate(images):
        pts, d = orb.detectAndCompute(im, None)
        pairs = kept = 0
        if previous is not None and d is not None and len(d) >= 2:
            pairs = len(previous)
            kept = sum(
                a.distance < 0.75 * b.distance
                for a, b in matcher.knnMatch(previous, d, k=2)
            )
        previous = d
        blocks = im[:264].reshape(33, 8, 60, 8).std((1, 3))
        lap = cv2.Laplacian(im, cv2.CV_32F)
        noise = (
            cv2.filter2D(im, cv2.CV_32F, np.outer([1, -2, 1], [1, -2, 1]).astype("f"))
            / 6
        )
        valid = i > 0 and ok[i] and ok[i - 1] and t[i] - t[i - 1] < 0.15
        yield {
            "i": i,
            "t": t[i],
            "features": len(pts),
            "pairs": pairs,
            "matches": kept,
            "mean": im.mean(),
            "contrast": im.std(),
            "noise": np.median(abs(noise)) / 0.67449,
            "lap": lap.var(),
            "flat": (blocks < 5).mean(),
            "speed": speed[i - 1] if valid else np.nan,
            "turn": turn[i - 1] if valid else np.nan,
            "dt": t[i] - t[i - 1] if valid else np.nan,
        }


def simulation():
    maxima = []
    for name in ("metre/home", "factory", "metre/ranch"):
        base = ROOT / "out/f" / name
        trace = [json.loads(x) for x in (base / "trace.jsonl").read_text().splitlines()]
        t = np.array([r["time"] for r in trace])
        p, q = [
            np.array([r["camera"][k] for r in trace]) for k in ("position", "rotation")
        ]
        q = Rotation.from_quat(q)
        images = np.fromfile(base / "raw.gray", "u1").reshape(len(t), 270, 480)
        ids = tum.cadence(t)
        rows = list(
            descriptors(
                tum.codec(images[ids])[0],
                t[ids],
                p[ids],
                q[ids],
                np.ones(len(ids), bool),
            )
        )
        build.dump(OUT / (name.split("/")[-1] + "-images.csv"), rows)
        maxima.append([max(x) for x in motion(t, p, q)])
    for i in range(8):
        a = np.fromfile(ROOT / f"out/c/replay/path/{i}.f64", "<f8").reshape(-1, 25)
        mask = np.diff(a[:, 1]) > 0
        maxima.append(
            [
                np.max(x[mask])
                for x in motion(a[:, 1], a[:, 5:8], Rotation.from_quat(a[:, 21:]))
            ]
        )
    np.savetxt(OUT / "limits.txt", maxima)
    print("sim max", np.max(maxima, axis=0), flush=True)


def projection(rec):
    root = tum.TUM / rec.seq
    paths = sorted((root / "depth").glob("*.png"))
    dt = np.array([float(x.stem) for x in paths])
    table = np.loadtxt(root / "groundtruth.txt")
    epoch = float(min((root / "rgb").glob("*.png")).stem) - 1
    dt -= epoch
    table[:, 0] -= epoch
    t = rec.times[rec.sample]
    ids = tum.nearest(dt, t)
    dms = (dt[ids] - t) * 1000
    gms = (table[tum.nearest(table[:, 0], t), 0] - t) * 1000
    fx, fy, cx, cy, *dist = tum.CAMERAS[rec.seq[0]]
    k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])
    maps = cv2.initUndistortRectifyMap(
        k, np.array(dist), None, k, (640, 480), cv2.CV_32FC1
    )
    f = np.array([fx, fy])
    c = np.array([cx, cy])
    calib = tum.lens(rec.seq, True) * [480, 270, 480, 270]
    np.testing.assert_allclose(
        calib, np.r_[f * 0.75, (c + [0.5, -59.5]) * 0.75], atol=1e-8
    )
    p, q, valid = tum.pose_table(table, t)
    q = q * tum.FLIP
    # Compare against a full-frustum to sensor map with uncorrected radial
    # distortion, as if projection and decoded luma used different lenses.
    errors = []
    common = []
    earlier, qr, ok1 = tum.pose_table(table, t - 0.015)
    later, ql, ok2 = tum.pose_table(table, t + 0.015)
    velocity = (later - earlier) / 0.03
    omega = (ql * qr.inv()).as_rotvec() / 0.03

    delayed = tum.nearest(dt, t + 0.020)
    for i in range(0, len(t) - 2, 3):
        if abs(dms[i]) > 15 or not valid[i : i + 3].all() or t[i + 1] - t[i] > 0.15:
            continue
        a, b = rec.feed[i : i + 2]
        src = cv2.goodFeaturesToTrack(a, 400, 0.01, 7)
        if src is None:
            continue
        dst, s, _ = cv2.calcOpticalFlowPyrLK(a, b, src, None)
        back, r, _ = cv2.calcOpticalFlowPyrLK(b, a, dst, None)
        keep = (s * r).ravel().astype(bool) & (
            np.linalg.norm((src - back)[:, 0], axis=1) < 0.5
        )
        xy = src[keep, 0]
        target = dst[keep, 0]
        z = tum.filter_depth(
            cv2.remap(tum.read_png(paths[ids[i]], True), *maps, cv2.INTER_NEAREST)
        )
        uv = (xy + 0.5) / 0.75 + [-0.5, 59.5]
        x, y = np.rint(uv).astype(int).T
        depth = z[y, x] / 5000
        good = depth > 0
        if not good.any():
            continue
        xyz = (
            q[i].apply(
                np.column_stack(((uv[good] - c) / f, np.ones(good.sum())))
                * depth[good, None]
            )
            + p[i]
        )

        def project(j, offset=0, xyz=xyz):
            pt = q[j].inv().apply(xyz - p[j])
            return pt[:, :2] / pt[:, 2:] * calib[:2] + calib[2:] - 0.5 + offset

        expected = project(i + 1)
        # Published arrival delay is not necessarily the exposure offset.
        # Score the alternative on only features valid under both associations.
        j = delayed[i]
        if abs(dt[j] - t[i] - 0.020) <= 0.015:
            alt = tum.filter_depth(
                cv2.remap(tum.read_png(paths[j], True), *maps, cv2.INTER_NEAREST)
            )
            zz = alt[y[good], x[good]] / 5000
            both = zz > 0
            world = p[i] + (xyz - p[i]) * (zz / depth[good])[:, None]
            residual = np.column_stack(
                [
                    np.linalg.norm(value - target[good], axis=1)
                    for value in [expected, project(i + 1, xyz=world)]
                ]
            )
            common.append(residual[both])

        def err(v, target=target, good=good):
            return np.linalg.norm(v - target[good], axis=1)

        # Linearised rolling readout in either direction, full sensor ±30 ms.
        shutter = []
        for sign in (1, -1):
            if not (ok1[i : i + 2] & ok2[i : i + 2]).all():
                shutter.append(np.full(len(expected), np.nan))
                continue
            times = (
                (np.stack([xy[good, 1], target[good, 1]]) + 0.5 - 135)
                / 360
                * (sign * 0.030)
            )
            source = (
                Rotation.from_rotvec(times[0, :, None] * omega[i]).apply(xyz - p[i])
                + p[i]
                + times[0, :, None] * velocity[i]
            )
            local = (
                (Rotation.from_rotvec(times[1, :, None] * omega[i + 1]) * q[i + 1])
                .inv()
                .apply(source - p[i + 1] - times[1, :, None] * velocity[i + 1])
            )
            shutter.append(
                err(local[:, :2] / local[:, 2:] * calib[:2] + calib[2:] - 0.5)
            )
        normalized = (expected + 0.5 - calib[2:]) / calib[:2]
        warped = cv2.projectPoints(
            np.c_[normalized, np.ones(len(normalized))],
            np.zeros(3),
            np.zeros(3),
            k,
            np.array(dist),
        )[0][:, 0]
        errors.append(
            np.column_stack(
                [
                    xy[good, 1],
                    err(expected),
                    err(project(i + 1, [0, 45])),
                    err(project(i + 2)),
                    expected - target[good],
                    err((warped + [0.5, -59.5]) * 0.75 - 0.5),
                    *shutter,
                ]
            )
        )
    row = {
        "seq": rec.seq,
        "depth_ms": np.median(dms),
        "depth95": np.quantile(abs(dms), 0.95),
        "gt_ms": np.median(gms),
        "gt95": np.quantile(abs(gms), 0.95),
        "missing": int((abs(dms) > 15).sum()),
        "pairs": len(errors),
    }
    data = np.concatenate(errors) if errors else np.empty((0, 9))
    row["points"] = len(data)
    control = np.concatenate(common) if common else np.empty((0, 2))
    row["paired"] = len(control)
    row["at_zero"], row["at_20"] = (
        np.median(control, axis=0) if len(control) else [np.nan, np.nan]
    )
    for name, v in zip(
        ["y", "px", "bad_crop", "late", "du", "dv", "mismatch", "roll_down", "roll_up"],
        data.T,
    ):
        v = v[np.isfinite(v)]
        row[name] = np.median(v) if len(v) else np.nan
        row[name + "95"] = np.quantile(v, 0.95) if len(v) else np.nan
    for name, mask in [("top", data[:, 0] < 90), ("bottom", data[:, 0] > 180)]:
        row[name] = np.median(data[mask, 1]) if mask.any() else np.nan
    print(row, flush=True)
    return row


if __name__ == "__main__":
    cv2.setNumThreads(1)
    OUT.mkdir(exist_ok=True)
    simulation()
    optics = []
    for seq in fetch.SIZES:
        fetch.space(0)
        rec = tum.Recording(seq, controls=True)
        i = rec.sample
        build.dump(
            OUT / (seq + "-images.csv"),
            list(descriptors(rec.feed, rec.times[i], *[a[i] for a in rec.pose])),
        )
        optics.append(projection(rec))
        build.dump(OUT / "optics.csv", optics)
        colmap(rec)
        del rec
