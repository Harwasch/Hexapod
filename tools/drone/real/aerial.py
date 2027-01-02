"""JB3D pose-only stress test, entirely outside the range calibration split."""

import os
import re

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import tum
from aerial_fetch import CLIP


def reference(fps):
    rows = []
    with (CLIP / "images_30fps.txt").open() as poses:
        for line in poses:
            if line.startswith("#") or not line.strip():
                continue
            fields = line.split()
            if (
                len(fields) != 10
                or fields[-2] != "0"
                or not re.fullmatch(r"\d{8}\.png", fields[-1])
            ):
                raise ValueError("bad tower pose")
            q = Rotation.from_quat([float(fields[j]) for j in [2, 3, 4, 1]]).inv()
            p = -q.apply(list(map(float, fields[5:8])))
            rows.append([1 + int(fields[-1][:8]) / fps, *p, *q.as_quat()])
    return np.array(sorted(rows))


def metric(images, k, p, q, partners=None):
    # Derive sparse optical z only from prefix motion and prefix optical flow.
    # Reject points behind either lens and inconsistent reprojections.
    a = images[-1]
    pts = cv2.goodFeaturesToTrack(a, 2500, 0.006, 5)
    if pts is None:
        return []
    keys = []
    last = np.zeros_like(a, dtype=np.float32)
    for j, b in enumerate(images[:-1]):
        if np.linalg.norm(p[j] - p[-1]) < 0.1:
            continue
        target, st, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, None)
        back, ok, _ = cv2.calcOpticalFlowPyrLK(b, a, target, None)
        valid = (st * ok).ravel().astype(bool) & (
            np.linalg.norm((pts - back)[:, 0], axis=1) < 1
        )
        x, y = pts[valid, 0], target[valid, 0]
        if len(x) < 12:
            continue
        rot = (q[j] * tum.FLIP).inv()
        r = (rot * q[-1] * tum.FLIP).as_matrix()
        t = rot.apply(p[-1] - p[j])
        xyz = cv2.triangulatePoints(k @ np.eye(3, 4), k @ np.c_[r, t], x.T, y.T)
        keep = abs(xyz[3]) > 1e-7
        xyz = xyz[:3, keep] / xyz[3:, keep]
        other = r @ xyz + t[:, None]

        def projects(points, uv, keep=keep):
            return (points[2] > 0.2) & (
                np.linalg.norm(
                    ((k @ points)[:2] / np.maximum(points[2], 0.2)).T - uv[keep], axis=1
                )
                < 1.0
            )

        good = projects(xyz, x) & projects(other, y)
        d = np.zeros_like(last)
        for uv, z, grid in ((x, xyz[2], last), (y, other[2], d)):
            for (col, row), depth in zip(
                np.rint(uv[keep][good]).astype(int), z[good], strict=True
            ):
                if 3 <= col < 637 and 3 <= row < 477:
                    grid[row - 2 : row + 3, col - 2 : col + 3] = depth
                    if partners is not None and grid is last:
                        partners[row - 2 : row + 3, col - 2 : col + 3] = j
        keys.append((j, p[j], q[j], d))
    keys.append((-1, p[-1], q[-1], last))
    return keys


class Tower(tum.Recording):
    seq = "JB3D_tower"
    truth = None
    pitch = np.radians(-30.0)

    def intrinsics(self, feed):
        return self.flight, self.phone

    def __init__(self):
        with (CLIP / "video.MP4").open("rb") as src:
            if src.read(8)[4:] != b"ftyp":
                raise ValueError("not MP4")
        with (CLIP / "cameras.txt").open() as src:
            camera = next(line.split() for line in src if not line.startswith("#"))
        if camera[:4] != ["0", "RADIAL", "3840", "2160"]:
            raise ValueError("unexpected camera")
        f, cx, cy, a, b = map(float, camera[4:])
        self.flight = np.array([f / 3840, f / 2160, cx / 3840, cy / 2160])
        self.phone = np.array([f / 3840, f / 2880, cx / 3840, (cy + 360) / 2880])

        def maps(scale):
            k = np.array(
                [
                    [f / scale, 0, cx / scale - 0.5],
                    [0, f / scale, cy / scale - 0.5],
                    [0, 0, 1],
                ]
            )
            return k, cv2.initUndistortRectifyMap(
                k,
                np.array([a, b, 0, 0]),
                None,
                k,
                (3840 // scale, 2160 // scale),
                cv2.CV_32FC1,
            )

        k, scan_map = maps(6)
        k[1, 2] += 60
        _, flight_map = maps(8)
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "protocol_whitelist;file"
        video = cv2.VideoCapture(
            str(CLIP / "video.MP4"), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 1]
        )
        fps = video.get(cv2.CAP_PROP_FPS)
        if not 29 < fps < 31 or video.get(cv2.CAP_PROP_FRAME_COUNT) != 933:
            raise ValueError("flight timing")
        table = reference(fps)
        # Poses prior to index 110 occur only every tenth frame.
        scan_times, images, times, raw = [], [], [], []
        try:
            for _ in range(933):
                if not video.grab():
                    raise ValueError("truncated flight")
                t = video.get(cv2.CAP_PROP_POS_MSEC) / 1000
                index = int(np.floor(t * fps + 0.5))
                scan = index in range(114, 170, 8)
                if not scan and index < 172:
                    continue
                ok, pic = video.retrieve()
                if not ok or pic.shape != (2160, 3840, 3):
                    raise ValueError("bad frame")
                size, m = ((640, 360), scan_map) if scan else ((480, 270), flight_map)
                gray = cv2.cvtColor(pic, cv2.COLOR_BGR2GRAY)
                im = cv2.remap(
                    cv2.resize(gray, size, interpolation=cv2.INTER_AREA),
                    *m,
                    cv2.INTER_LINEAR,
                )
                if scan:
                    scan_times.append(1 + t)
                    images.append(np.pad(im, ((60, 60), (0, 0))))
                else:
                    raw.append(im)
                    times.append(1 + t)
        finally:
            video.release()
        if len(images) != 7 or len(raw) != 761 or not np.all(np.diff(times) > 0):
            raise ValueError("unexpected frame PTS")
        p, q, ok = tum.pose_table(table, np.array(scan_times))
        if not ok.all():
            raise ValueError("missing prefix poses")
        self.keys = {}
        for mono, views in [
            (True, tum.visual(images, k, self.pitch)),
            (False, metric(images, k, p, q)),
        ]:
            self.keys[mono] = [
                tum.doubles(scan_times[i], *pos, *rot.as_quat())
                + images[i].tobytes()
                + d.astype("<f4").tobytes()
                for i, pos, rot, d in views
            ]
        self.origin = p[-1]
        self.align = Rotation.from_euler("x", self.pitch) * q[-1].inv()
        self.times = np.array(times)
        self.pose = tum.pose_table(table, self.times)
        self.arrival = tum.pose_table(table, self.times + tum.LAG)
        self.speed = tum.telemetry(table, self.times + tum.LAG, self.pitch)
        self.raw = np.stack(raw)
        self.sample = tum.cadence(self.times)
        self.feed, self.bps = tum.codec(self.raw[self.sample])
