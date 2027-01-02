"""TUM RGB-D preparation. Only flight luma and optional velocity cross the replay pipe."""

import subprocess
from pathlib import Path

import cv2
import imageio_ffmpeg
import numpy as np
from scipy.spatial.transform import Rotation, Slerp

TUM = Path.home() / ".cache/drone-scan/data/tum"
CAMERAS = {
    "1": (517.3, 516.5, 318.6, 255.3, 0.2624, -0.9531, -0.0054, 0.0026, 1.1633),
    "2": (520.9, 521.0, 325.1, 249.7, 0.2312, -0.7849, -0.0033, -0.0001, 0.9172),
    "3": (535.4, 539.2, 320.1, 247.6, 0, 0, 0, 0, 0),
}
FLIP = Rotation.from_euler("x", 180, degrees=True)
ROOM = Rotation.from_euler("x", -90, degrees=True)
LAG = 0.08
RATE = 1_000_000


def lens(seq, feed):
    fx, fy, cx, cy, *_ = CAMERAS[seq[0]]
    top = 60 if feed else 0
    return np.array(
        [
            fx / 640,
            fy / (480 - 2 * top),
            (cx + 0.5) / 640,
            (cy + 0.5 - top) / (480 - 2 * top),
        ]
    )


def nearest(times, at):
    j = np.clip(np.searchsorted(times, at), 1, len(times) - 1)
    return j - (np.abs(at - times[j - 1]) <= np.abs(times[j] - at))


def cadence(times):
    targets = np.arange(times[0], times[-1] + 1e-6, 0.1)
    ids = nearest(times, targets)
    return ids[abs(times[ids] - targets) < 0.05]


def codec(images):
    """No files. One encoder and decoder thread. Keep the actual byte count."""
    exe = imageio_ffmpeg.get_ffmpeg_exe()

    def run(args, data):
        return subprocess.run(
            [exe, "-loglevel", "error", "-threads", "1", *args, "pipe:1"],
            input=data,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout

    stream = run(
        [
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-s",
            "480x270",
            "-r",
            "10",
            "-i",
            "pipe:0",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "zerolatency",
            "-threads",
            "1",
            "-b:v",
            str(RATE),
            "-maxrate",
            str(RATE),
            "-bufsize",
            str(RATE // 2),
            "-g",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "h264",
        ],
        images.tobytes(),
    )
    data = run(
        [
            "-f",
            "h264",
            "-i",
            "pipe:0",
            "-threads",
            "1",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
        ],
        stream,
    )
    return np.frombuffer(data, np.uint8).reshape(images.shape), 80 * len(stream) / len(
        images
    )


def pose_table(table, t):
    times = table[:, 0]
    ok = abs(times[nearest(times, t)] - t) <= 0.015
    j = np.clip(np.searchsorted(times, t), 1, len(times) - 1)
    ok &= (times[j] - times[j - 1] <= 0.035) & (t >= times[0]) & (t <= times[-1])
    pos = np.stack([np.interp(t, times, col) for col in table[:, 1:4].T], axis=1)
    q = Slerp(times, Rotation.from_quat(table[:, 4:]))(np.clip(t, times[0], times[-1]))
    return ROOM.apply(pos), ROOM * q * FLIP, ok


def telemetry(table, t, pitch):
    # Most recently delivered 10 Hz packet. Difference over the preceding
    # sample period, quantised in horizontal world axes before yaw rotation.
    tick = np.floor((t + 0.000001 - 0.04) * 10) / 10
    p, q, ok = pose_table(table, tick)
    prev, _, valid = pose_table(table, tick - 0.1)
    f = (q * Rotation.from_euler("x", -pitch)).apply([0, 0, -1])
    yaw = np.arctan2(-f[:, 0], -f[:, 2])
    vel = Rotation.from_euler("y", -yaw[:, None]).apply(np.round((p - prev) * 10, 1))
    vel[~(ok & valid)] = np.nan
    return np.column_stack((tick + 0.04, vel))


def visual(images, k, pitch):
    """Two-view RGB-only scan. Monocular scale is unobservable."""
    cv2.setRNGSeed(7)
    a = images[-1]
    corners = cv2.goodFeaturesToTrack(a, 2200, 0.006, 5)
    if corners is None or len(corners) < 40:
        return []
    for j in range(len(images) - 1):
        b = images[j]
        nxt, status, _ = cv2.calcOpticalFlowPyrLK(a, b, corners, None)
        back, st, _ = cv2.calcOpticalFlowPyrLK(b, a, nxt, None)
        keep = ((status * st).ravel() > 0) & (
            np.linalg.norm((back - corners)[:, 0], axis=1) < 1.0
        )
        x, y = corners[keep, 0], nxt[keep, 0]
        if len(x) < 40:
            continue
        e, m = cv2.findEssentialMat(
            x, y, k, method=cv2.RANSAC, prob=0.999, threshold=1.0
        )
        if e is None or e.shape != (3, 3):
            continue
        n, r, t, mask = cv2.recoverPose(e, x, y, k, mask=m)
        if n < 40:
            continue
        # Fixed 20 cm assumed scan span. No metric datum from either part.
        t *= 0.2
        xyz = cv2.triangulatePoints(k @ np.eye(3, 4), k @ np.c_[r, t], x.T, y.T)
        valid = mask.ravel() > 0
        xyz = xyz[:3, valid] / xyz[3:, valid]

        def sparse(uv, z, valid=valid):
            d = np.zeros(a.shape, np.float32)
            for (u, v), depth in zip(np.rint(uv[valid]).astype(int), z):
                if 0.3 < depth < 6 and 3 <= u < 637 and 3 <= v < 477:
                    d[v - 2 : v + 3, u - 2 : u + 3] = depth
            return d

        anchor = Rotation.from_euler("x", pitch) * FLIP
        return [
            (
                j,
                anchor.apply((-r.T @ t).ravel()),
                anchor * Rotation.from_matrix(r.T) * FLIP,
                sparse(y, (r @ xyz + t)[2]),
            ),
            (-1, np.zeros(3), anchor * FLIP, sparse(x, xyz[2])),
        ]
    return []


def filter_depth(grid):
    # Reject holes and silhouettes before point sampling. All 49 neighbours
    # must be valid, within the band and locally consistent.
    kernel = np.ones((7, 7), np.uint8)
    lo, hi = cv2.erode(grid, kernel), cv2.dilate(grid, kernel)
    return np.where((lo >= 4000) & (hi <= 15000) & (hi - lo <= 0.03 * grid), grid, 0)


def read_png(path, depth):
    with path.open("rb") as file:
        header = file.read(26)
    if (
        header[:8] != b"\x89PNG\r\n\x1a\n"
        or header[12:16] != b"IHDR"
        or header[16:24] != bytes.fromhex("00000280000001e0")
        or header[24] != (16 if depth else 8)
    ):
        raise ValueError("unexpected PNG header")
    im = cv2.imread(str(path), cv2.IMREAD_UNCHANGED if depth else cv2.IMREAD_GRAYSCALE)
    if (
        im is None
        or im.shape != (480, 640)
        or im.dtype != (np.uint16 if depth else np.uint8)
    ):
        raise ValueError("invalid recording image")
    return im


def doubles(*values):
    return np.array(values, dtype="<f8").tobytes()


def grid_xy(feed):
    y, x = np.indices((36, 64))
    return (x * 10 + 5).ravel(), (
        (y * 10 + 65) if feed else ((y + 0.5) * 480 / 36).astype(int)
    ).ravel()


class Recording:
    def __init__(self, seq, whole=False, controls=False, evidence=False):
        import phone

        self.seq = seq
        self.pitch = np.radians(
            -85 if seq == "1_floor" else {"1": -45, "2": 0, "3": -85}[seq[0]]
        )
        root = TUM / seq

        def paths(kind):
            files = sorted((root / kind).glob("*.png"))
            return files, np.array([float(f.stem) for f in files])

        rgb, t = paths("rgb")
        dep, dt = paths("depth")
        table = np.loadtxt(root / "groundtruth.txt")
        if table.shape[1] != 8 or not np.isfinite(table).all():
            raise ValueError("bad trajectory")
        epoch = t[0] - 1
        t -= epoch
        dt -= epoch
        table[:, 0] -= epoch
        fx, fy, cx, cy, *dist = CAMERAS[seq[0]]
        k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])
        maps = cv2.initUndistortRectifyMap(
            k, np.array(dist), None, k, (640, 480), cv2.CV_32FC1
        )

        def image(i):
            return cv2.remap(read_png(rgb[i], False), *maps, cv2.INTER_LINEAR)

        ids = nearest(dt, t)

        def depth(i):
            if abs(t[i] - dt[ids[i]]) > 0.015:
                return np.zeros((480, 640), np.uint16)
            return cv2.remap(read_png(dep[ids[i]], True), *maps, cv2.INTER_NEAREST)

        # Split on time only, including a guard interval for asynchronous depth.
        scan, test = phone.split(t, whole)
        p, q, ok = pose_table(table, t[scan])
        scan, p, q = scan[ok], p[ok], q[ok]
        if not len(scan):
            raise ValueError("no scan poses")
        images = [image(i) for i in scan]
        self.keys = {}
        self.partners = [] if evidence else None
        for mono in [False] if controls else [False, True]:
            keys = (
                phone.metric_keys(images, k, t[scan], p, q, provenance=self.partners)
                if mono
                else [
                    (j, p[j], q[j], depth(i).astype(np.float32) / 5000)
                    for j, i in enumerate(scan)
                ]
            )
            self.keys[mono] = [
                doubles(t[scan[j]], *pos, *rot.as_quat())
                + images[j].tobytes()
                + d.astype("<f4").tobytes()
                for j, pos, rot, d in keys
            ]
        self.origin = np.zeros(3)
        self.align = Rotation.identity()
        if whole:
            self.prefix_helpers = phone.packets(
                table, t[test] + LAG, p[t[scan] < 3][-1, 1]
            )
        self.helpers = phone.packets(table, t[test] + LAG, p[-1, 1])
        self.times = t[test]
        self.pose = pose_table(table, self.times)
        self.arrival = pose_table(table, self.times + LAG)
        self.speed = telemetry(table, self.times + LAG, self.pitch)
        if controls:
            self.sample = cadence(self.times)
            self.feed, self.bps = codec(
                np.stack(
                    [
                        cv2.resize(
                            image(test[i])[60:420],
                            (480, 270),
                            interpolation=cv2.INTER_AREA,
                        )
                        for i in self.sample
                    ]
                )
            )
            return
        self.raw = np.empty((len(test), 480, 640), np.uint8)
        self.truth = np.empty((2, len(test), 2304), np.uint16)
        coords = [grid_xy(feed) for feed in (False, True)]
        for j, i in enumerate(test):
            self.raw[j] = image(i)
            z = filter_depth(depth(i))
            for feed, (x, y) in enumerate(coords):
                self.truth[feed, j] = z[y, x]
        self.sample = cadence(self.times)
        cropped = np.stack(
            [
                cv2.resize(
                    self.raw[i, 60:420], (480, 270), interpolation=cv2.INTER_AREA
                )
                for i in self.sample
            ]
        )
        self.feed, self.bps = codec(cropped)

    def indices(self, feed):
        return self.sample if feed else np.arange(len(self.times))

    def intrinsics(self, feed):
        return lens(self.seq, feed), lens(self.seq, False)

    def send(self, out, feed, mono, speed):
        keys = self.keys[mono]
        flight_lens, scan_lens = self.intrinsics(feed)
        images = self.feed if feed else self.raw
        out.write(
            doubles(
                images.shape[2],
                images.shape[1],
                len(keys),
                len(images),
                self.pitch,
                0.08 if mono else 0.02,
                *flight_lens,
                *scan_lens,
            )
        )
        for key in keys:
            out.write(key)
        for i, frame in zip(self.indices(feed), images, strict=True):
            stamp = self.times[i] + LAG
            if speed == "helpers":
                packet = self.helpers[i]
            else:
                partial = self.speed[i] if speed else [stamp, np.nan, np.nan, np.nan]
                packet = [*partial, *([np.nan] * 4), self.pitch]
            out.write(doubles(stamp, *packet))
            out.write(frame)
