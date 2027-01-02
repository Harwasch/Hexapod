"""Counterfactuals on planted sensor and triangulation inputs to actual Survey."""

import json
import sys
import tempfile
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import air
import capture
import compose
import faults
import passages
import personal
import score
import test_faults


def repeated(exe, kind, mono):
    # Compare to a planted occupied cube, even for objects too fine for
    # two screened depth witnesses. No truth is sent in the flight stream.
    cell = (0, 0, -7)
    center = (np.array(cell) + 0.5) * 0.16
    code = int(score.cell_id(cell)[0])
    rec = personal.Run.__new__(personal.Run)
    personal.set_lens(rec, np.array([0.9, 1.6, 0.5, 0.5]))
    rec.sample = np.arange(0)
    rec.feed = np.zeros((0, 270, 480), "u1")
    rec.keys = {mono: []}
    rec.sensor = []
    rec.partners = []
    y, x = np.indices((81, 144))
    rays = np.stack(
        ((x + 0.5 - 72) / 129.6, (40.5 - y) / 129.6, -np.ones_like(x)), axis=-1
    )
    for k, angle in enumerate([-32, -12, 12, 32, 32, 12, -12, -32]):
        q = Rotation.from_euler("y", angle, degrees=True)
        v = q.apply(rays.reshape(-1, 3)).reshape(rays.shape)
        origin = center + q.apply([0, 0, 1.08])
        d = (-2.15 - origin[2]) / v[:, :, 2]
        # The target and a small column beside it. Rays grazing the
        # column cannot serve as independent evidence through the target.
        face = (center[2] - origin[2]) / v[:, :, 2]
        u = origin[0] + v[:, :, 0] * face - center[0]
        h = origin[1] + v[:, :, 1] * face - center[1]
        column = (u > 0.115) & (u < 0.23)
        if kind == "post":
            d = np.where(abs(u + 0.047) < 0.009, face, d)
        elif kind == "cable":
            d = np.where(abs(h - 0.04) < 0.004, face, d)
        elif kind == "drift":
            # Every camera on both passes is reported 14 cm too deep.
            d = (center[2] - 0.055 - origin[2]) / v[:, :, 2]
            origin[2] -= 0.14
        elif kind not in ("glass", "moved_box", "dark"):
            raise ValueError("unknown plant")
        # Glass and dark surfaces give a stable background return. The
        # moved box arrives after the last exposure in open space.
        if kind != "moved_box":
            d = np.where(column, face, d)
        scan = np.where((d > 0) & (d < 5), d, 0).astype("f")
        rec.sensor.append(scan)
        z = personal.scan_view(capture.screened(scan), cv2.INTER_NEAREST_EXACT)
        im = np.full_like(z, 12 if kind == "dark" else 120, dtype="u1")
        rec.keys[mono].append(personal.key(1 + k * 0.33, origin, q, im, z))
        rec.partners.append(np.full(z.shape, (k + 1) % 8, np.int16))
    trace = {"targets": {code}}
    out = score.run(exe, rec, True, mono, False, audit=trace)
    free = {tuple(x) for x in out[2][:, :3]} & {cell}
    rows = air.evaluate(rec, mono, free, trace, {"original": {code}})
    return {label: d["original"]["wrong"] for label, d in rows.items()}


def run(exe):
    for label in faults.CAUSES:
        results = {}
        hit = test_faults.planted(label, exe, results)
        assert hit["cause"][label] == 1
        print(label, json.dumps(results), flush=True)
    for mono in (False, True):
        for kind in ("post", "cable", "glass", "dark", "drift", "moved_box"):
            print(mono, kind, json.dumps(repeated(exe, kind, mono)), flush=True)
        for width in (80, 100, 120):
            for length in (1, 8):
                print(
                    mono,
                    width,
                    length,
                    json.dumps(passages.room(width, length, mono)),
                    flush=True,
                )


if __name__ == "__main__":
    cv2.setNumThreads(1)
    with tempfile.TemporaryDirectory() as tmp:
        compose.CACHE = Path(tmp) / "build"
        exe = compose.build(compose.resolve("f1ab79924"), compose.resolve("b0046a143"))
        run(exe)
