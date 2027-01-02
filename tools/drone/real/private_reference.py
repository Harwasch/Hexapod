"""A private scratch mount and a networkless COLMAP worker, separate from Replay."""

import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import capture
import optics
import personal
import private_selection
import tum

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / ".cache/drone-scan"
MOUNT = ROOT / "jail-out" / HERE.parents[2].name


def isolated(work, task):
    # Same namespace and cleared environment as bin/jail. The desktop can
    # create a namespace directly. The sandbox has the pre-mounted jail daemon.
    script = "/repo/tools/drone/real/private_worker.py"
    env = [
        "env",
        "OPENBLAS_NUM_THREADS=1",
        "OMP_NUM_THREADS=1",
        "MKL_NUM_THREADS=1",
        "/usr/bin/python3",
        "-IB",
        script,
    ]
    if work.is_relative_to(MOUNT):
        cmd = [
            ROOT / "bin/jail",
            *env,
            str(Path("/out") / work.relative_to(MOUNT)),
            task,
        ]
    else:
        cmd = [
            "bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "HOME",
            "/tmp",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--dir",
            "/etc",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            MOUNT / "lib",
            "/out/lib",
            "--ro-bind",
            HERE / "private_worker.py",
            script,
            "--ro-bind",
            HERE / "colmap_worker.py",
            "/repo/tools/drone/real/colmap_worker.py",
            "--ro-bind",
            HERE / "private_selection.py",
            "/repo/tools/drone/real/private_selection.py",
            "--bind",
            work,
            "/out/work",
            "--chdir",
            "/out",
            "--",
            *env,
            "/out/work",
            task,
        ]
    subprocess.run(
        cmd,
        cwd=HERE,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=1190,
    )


def compare(rec):
    keys = rec.keys[False]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with (folder / "input").open("xb") as out:
            out.write(np.array([len(keys), len(rec.feed)], "<i4").tobytes())
            out.write(tum.doubles(*(rec.flight * [480, 270, 480, 270])))
            for item in keys:
                p, q, image, z = optics.keyview(item)
                out.write(np.c_[q.as_matrix(), p].astype("<f8").tobytes())
                out.write(optics.crop(image).tobytes())
                out.write(optics.crop(z, cv2.INTER_NEAREST_EXACT).tobytes())
            out.write(rec.feed)
        isolated(folder, "reference")
        p, q, valid = rec.pose
        correct = np.zeros(len(p), bool)
        errors = []
        angles = []
        found = 0
        with (folder / "output").open() as stream:
            for i, line in zip(range(len(p)), stream, strict=True):
                tag, index, _, count, *raw = line.split()
                capture.check(tag == "pose" and int(index) == i and len(raw) == 12)
                if not float(count):
                    continue
                found += 1
                if not valid[i]:
                    continue
                pose = np.array(raw, float).reshape(3, 4)
                e = np.linalg.norm(p[i] - pose[:, 3])
                r = np.degrees(
                    (
                        Rotation.from_matrix(pose[:, :3]).inv() * q[i] * tum.FLIP
                    ).magnitude()
                )
                errors.append(e)
                angles.append(r)
                correct[i] = e <= 0.2 and r <= 5
        cap, nrefs = private_selection.limits(len(keys), len(p))
        return correct, {
            "feature_cap": int(cap),
            "scan_cap": int(nrefs),
            "registered": found,
            "scored": len(errors),
            "correct": int(sum(correct)),
            "position_cm": personal.quant(np.array(errors)),
            "turn_deg": personal.quant(np.array(angles), 1),
        }


def film_models(frames, scan, flight):
    # Reconstruct the prefix independently. No bundle-adjusted test observations
    # can affect the scan or the tracker camera model.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        stride = max(1, int(np.ceil(len(flight) / 360)))
        for name, indices in (("scan", scan), ("full", np.r_[scan, flight[::stride]])):
            folder = base / name / "frames"
            folder.mkdir(parents=True)
            for i in indices:
                capture.check(cv2.imwrite(str(folder / f"{i:06}.png"), frames[i]))
        isolated(base, "film")
        return [
            np.load(base / (name + ".npy"), allow_pickle=False)
            for name in ("scan", "full")
        ]


def model(rows):
    ids = rows[:, 0].astype(int)
    matrices = rows[:, 4:].reshape(-1, 3, 4)
    return ids, matrices[:, :, 3], Rotation.from_matrix(matrices[:, :, :3]) * tum.FLIP


def film_sequence(frames, t):
    t = t - t[0] + 1
    ids = np.unique(tum.cadence(t))
    cut = 1 + min(5, (t[-1] - 1) * 0.4)
    scan = ids[t[ids] < cut][::2]
    flight = ids[t[ids] >= cut + 0.25]
    capture.check(len(scan) >= 5 and len(flight) > 0)
    prefix, full = film_models(frames, scan, flight)
    if min(len(prefix), len(full)) < 4:
        return None
    s, p, q = model(prefix)
    f, x, r = model(full)
    common, a, b = np.intersect1d(s, f, return_indices=True)
    if len(common) < 3:
        return None
    # Arbitrary gauge for a scale-dependent tracker. All scale and orientation
    # choices here use only its independent scan.
    axis = q[0].inv()
    span = np.linalg.norm(p - p[0], axis=1).max()
    if span < 1e-6:
        return None
    p = axis.apply(p - p[0]) * 0.65 / span
    q = axis * q
    rot = (q[a] * r[b].inv()).mean()
    delta = rot.apply(x[b] - x[b].mean(0))
    if np.sum(delta**2) < 1.0e-12:
        return None
    scale = np.sum(delta * (p[a] - p[a].mean(0))) / np.sum(delta**2)
    if not (0 < scale < 1e6):
        return None
    ref = rot.apply(x - x[b].mean(0)) * scale + p[a].mean(0)
    rec = personal.Run.__new__(personal.Run)
    focal, cx, cy = prefix[0, 1:4]
    personal.set_lens(rec, np.array([focal / 480, focal / 270, cx / 480, cy / 270]))
    images = [personal.scan_view(frames[i]) for i in s]
    fx, fy, cx, cy = rec.scan_k
    k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])
    sparse = personal.phone.metric_keys(images, k, t[s], p, q, measured=True)
    rec.keys = {
        True: [
            personal.key(t[s[j]], pos, ori, images[j], z) for j, pos, ori, z in sparse
        ]
    }
    rec.feed, rec.bps = tum.codec(np.stack([frames[i] for i in flight]))
    rec.times = t[flight]
    rec.sample = np.arange(len(flight))
    _, i, j = np.intersect1d(flight, f, return_indices=True)
    return rec, i, ref[j], (rot * r)[j], np.linalg.norm(ref[b] - p[a], axis=1)


def film_result(path, exe):
    frames, t = capture.video(path)
    sequence = film_sequence(frames, t)
    if sequence is None:
        return {"scale_unknown": 1, "registered": 0, "scored": 0, "passed": 0}
    rec, i, p, q, alignment = sequence
    raw = personal.score.run(exe, rec, True, True, False)[0]
    valid = np.isfinite(raw[i, 0])
    positions = raw[i[valid], 1:4]
    span = np.max(np.linalg.norm(p - p.mean(0), axis=1)) if len(p) else 0
    err = np.linalg.norm(positions - p[valid], axis=1)
    angles = (
        np.degrees((Rotation.from_quat(raw[i[valid], 4:]).inv() * q[valid]).magnitude())
        if valid.any()
        else []
    )
    return {
        "scale_unknown": 1,
        "frames": len(raw),
        "registered": len(i),
        "locks": int(np.isfinite(raw[:, 0]).sum()),
        "scored": len(err),
        "common": len(alignment),
        "alignment_pct_radius": personal.quant(alignment / span) if span > 1e-6 else [],
        "error_pct_radius": personal.quant(err / span) if span > 1e-6 else [],
        "turn_deg": personal.quant(np.array(angles), 1),
        "passed": 0,
    }
