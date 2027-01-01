"""Replay the historical XCTest protocol without sending test depth to Swift."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cv2
import numpy as np
from PIL import Image

import compose as c
import fetch
import tum


def executable(ref):
    work = c.CACHE / ("historical-" + ref)
    src = work / "Sources"
    for name in ("DroneKit", "DroneTrack"):
        folder = c.BASE + name + "/Sources/"
        for path in c.git("ls-tree", "-r", "--name-only", ref, folder).splitlines():
            rel = path.removeprefix(folder)
            if rel.startswith("Simulated/"):
                continue
            dest = src / rel
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(c.git("show", ref + ":" + path))
    (src / "Replay").mkdir(exist_ok=True)
    shutil.copy(c.HERE / "History.swift", src / "Replay")
    (work / "Package.swift").write_text(
        "".join(
            line.replace(', "DroneMission"', "")
            for line in (c.HERE / "Package.swift").read_text().splitlines(True)
            if '.target(name: "DroneMission"' not in line
        )
    )
    subprocess.run(
        [
            "swift",
            "build",
            "--disable-sandbox",
            "-j",
            "4",
            "-c",
            "release",
            "--product",
            "Replay",
        ],
        cwd=work,
        env={
            **os.environ,
            "HOME": str(c.CACHE),
            "XDG_CACHE_HOME": str(c.CACHE / "cache"),
            "SWIFTPM_MODULECACHE_OVERRIDE": str(c.CACHE / "module-cache"),
            "CLANG_MODULE_CACHE_PATH": str(c.CACHE / "module-cache"),
        },
        check=True,
    )
    return work / ".build/release/Replay"


def xyz():
    root = tum.TUM / "1_xyz"
    table = np.loadtxt(root / "groundtruth.txt")
    rgb, dep = [sorted((root / f).glob("*.png")) for f in ["rgb", "depth"]]
    t, dt = [np.array([float(f.stem) for f in files]) for files in (rgb, dep)]
    sel = tum.nearest(table[:, 0], t)
    ids = np.where(abs(t - table[sel, 0]) <= 0.015)[0]
    poses = table[sel[ids]].copy()
    poses[:, 0] = t[ids]
    z = np.empty((len(ids), 360, 480), np.uint16)
    trusted = np.zeros_like(z, dtype=bool)
    a = np.empty_like(z, dtype=np.uint8)
    for j, (i, d) in enumerate(zip(ids, tum.nearest(dt, t[ids]))):
        with Image.open(rgb[i]) as im:
            a[j] = im.convert("L").resize((480, 360))
        with Image.open(dep[d]) as im:
            z[j] = im.resize((480, 360), Image.Resampling.NEAREST)
            if abs(dt[d] - t[i]) <= 0.015:
                clean = tum.filter_depth(np.asarray(im))
                trusted[j] = (
                    np.asarray(
                        Image.fromarray(clean).resize(
                            (480, 360), Image.Resampling.NEAREST
                        )
                    )
                    > 0
                )
    return poses, a, z, trusted


def run(exe, data, first=30, crop=False, hz=False, codec=False, keystart=30):
    poses, a, z, trusted = data
    keys = np.arange(keystart - 26, keystart, 5)
    ids = np.arange(first, len(a))
    if hz:
        ids = ids[tum.cadence(poses[ids, 0])]
    b = a[ids, 45:315] if crop else a[ids]
    if codec:
        b = tum.codec(b)[0]
    with subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        header = tum.doubles(
            480,
            b.shape[1],
            len(keys),
            len(ids),
            *tum.lens("1", crop),
            *tum.lens("1", False),
        )
        prefix = b"".join(
            tum.doubles(*poses[i])
            + a[i].tobytes()
            + (z[i].astype("<f4") / 5000).tobytes()
            for i in keys
        )
        result = p.communicate(
            header
            + prefix
            + b"".join(
                tum.doubles(poses[i, 0]) + frame.tobytes() for i, frame in zip(ids, b)
            )
        )[0]
        if p.returncode:
            raise ValueError("history failed")
    confidence = []
    errors = []
    claims = []
    filtered = []
    filtered_claims = []
    maps = set()
    for row in result.splitlines():
        kind, i, *values = row.split()
        if kind == b"p":
            confidence.append(float(values[0]))
            continue
        x, y, w, h = map(int, values[:4])
        maps.add(i)
        truth = (
            z[
                ids[int(i)],
                (2 * y + 1) * b.shape[1] // (2 * h) + 45 * crop,
                (2 * x + 1) * 480 // (2 * w),
            ]
            / 5000
        )
        if truth:
            errors.append(float(values[4]) / truth - 1)
            claims.append(float(values[5]))
            if trusted[
                ids[int(i)],
                (2 * y + 1) * b.shape[1] // (2 * h) + 45 * crop,
                (2 * x + 1) * 480 // (2 * w),
            ]:
                filtered.append(errors[-1])
                filtered_claims.append(claims[-1])
    print(
        exe.parents[2].name,
        first,
        crop,
        hz,
        codec,
        keystart,
        len(ids),
        len(confidence),
        sum(x > 0.5 for x in confidence),
        len(maps),
        len(errors),
        *[100 * np.mean(np.square(x)) ** 0.5 if x else None for x in (errors, claims)],
        "filtered",
        len(filtered),
        *[
            100 * np.mean(np.square(x)) ** 0.5 if x else None
            for x in (filtered, filtered_claims)
        ],
        flush=True,
    )


if __name__ == "__main__":
    cv2.setNumThreads(1)
    fetch.space(0)
    for ref in ("c4d8b7659", "e24edbfc2"):
        exe = executable(ref)
        data = xyz()
        run(exe, data)
        run(exe, data, 30, True)
        run(exe, data, 30, True, True)
        run(exe, data, 30, True, True, True)
        run(exe, data, 60, True, True, True)
        run(exe, data, 60, True, True, True, 60)
        del data
    if "--history-only" not in sys.argv:
        subprocess.run([sys.executable, "-I", str(c.HERE / "optics.py")], check=True)
