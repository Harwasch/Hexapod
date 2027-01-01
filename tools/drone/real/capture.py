"""The allow-list for a single app capture. No directory enumeration or metadata discovery."""

import json
import os
import re
import stat
import struct
import zlib

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import tum

MAX_FRAMES = 7200
MAX_SECONDS = 190
WIDTH, HEIGHT = 480, 270


def check(ok):
    if not ok:
        raise ValueError("invalid input")


def regular(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        check(stat.S_ISREG(os.fstat(fd).st_mode))
    except Exception:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def limited(path, limit):
    with regular(path) as stream:
        data = stream.read(limit + 1)
        check(len(data) <= limit)
        return data


def plane(path, w, h, confidence):
    size = w * h
    packed = path.suffix in (".f32z", ".u8z")
    stride = 1 if confidence else (2 if path.suffix == ".f16" else 4)
    expected = size * stride
    raw = limited(path, expected + expected // 8 + 128)
    if packed:
        head = struct.pack(
            "<4sBBBBHH",
            b"HXDP",
            1,
            2 if confidence else 1,
            0 if confidence else 1,
            0,
            w,
            h,
        )
        check(raw.startswith(head))
        codec = zlib.decompressobj(-15)
        raw = codec.decompress(raw[len(head) :], expected + 1)
        check(
            codec.eof
            and not codec.unused_data
            and not codec.unconsumed_tail
            and len(raw) == expected
        )
        if not confidence:
            raw = np.frombuffer(raw, "u1").reshape(4, size).T.copy().tobytes()
    check(len(raw) == expected)
    if confidence:
        values = np.frombuffer(raw, "u1").reshape(h, w)
        check(values.max() <= 2)
        return values
    return (
        np.frombuffer(raw, "<f2" if stride == 2 else "<f4")
        .reshape(h, w)
        .astype(np.float32)
    )


def depth(root, row):
    ref = row.get("depth")
    if ref is None:
        return None
    w, h = ref["width"], ref["height"]
    check(isinstance(w, int) and isinstance(h, int) and 8 <= w <= 640 and 8 <= h <= 480)
    check(w * row["imageHeight"] == h * row["imageWidth"])
    base = f"depth_{row['index']:08d}"
    check(ref["file"] in [base + x for x in (".f32z", ".f16", ".f32")])
    check(ref["confidence"] in [base + ".u8", base + ".u8z"])
    z = plane(root / ref["file"], w, h, False)
    mask = plane(root / ref["confidence"], w, h, True)
    return np.where((mask == 2) & np.isfinite(z) & (z >= 0.3) & (z <= 5), z, 0)


def screened(z):
    kernel = np.ones((3, 3), "u1")
    lo = cv2.erode(z, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    hi = cv2.dilate(z, kernel)
    return np.where((lo > 0) & (hi - lo <= np.maximum(0.03, 0.03 * z)), z, 0)


def records(root):
    rows = []
    with regular(root / "frames.jsonl") as stream:
        while line := stream.readline(16385):
            check(len(line) <= 16384 and len(rows) < MAX_FRAMES)
            row = json.loads(line)
            check(row["index"] == len(rows))
            t = row["timestamp"]
            check(
                np.isfinite(t)
                and t <= MAX_SECONDS
                and (t > rows[-1]["timestamp"] if rows else t == 0)
            )
            if row.get("exposureDurationS") is not None:
                check(0 < row["exposureDurationS"] <= 1)
            rows.append(row)
    check(len(rows) >= 3)
    w, h = rows[0]["imageWidth"], rows[0]["imageHeight"]
    check(
        16 <= w <= 4096
        and 16 <= h <= 3072
        and all((r["imageWidth"], r["imageHeight"]) == (w, h) for r in rows)
    )
    k = np.array([r["intrinsics"] for r in rows], float).reshape(len(rows), 3, 3)
    check(
        np.isfinite(k).all()
        and np.allclose(k[:, 2], [0, 0, 1])
        and np.allclose(k[:, [0, 1], [1, 0]], 0)
    )
    check(
        (
            (k[:, 0, 0] > w * 0.2)
            & (k[:, 1, 1] > h * 0.2)
            & (k[:, 0, 2] > 0)
            & (k[:, 0, 2] < w)
            & (k[:, 1, 2] > 0)
            & (k[:, 1, 2] < h)
        ).all()
    )
    valid = np.array(
        [
            r.get("trackingState") == "normal" and r.get("transform") is not None
            for r in rows
        ]
    )
    poses = np.array(
        [
            r["transform"] if v else np.eye(4).ravel()
            for v, r in zip(valid, rows, strict=True)
        ],
        float,
    ).reshape(len(rows), 4, 4)
    check(np.isfinite(poses).all() and np.allclose(poses[:, 3], [0, 0, 0, 1]))
    rot = poses[:, :3, :3]
    check(
        np.allclose(rot.transpose(0, 2, 1) @ rot, np.eye(3), atol=0.002)
        and (np.linalg.det(rot) > 0.998).all()
    )
    return rows, k, poses[:, :3, 3], Rotation.from_matrix(rot), valid


def refined(root, count):
    """COLMAP images exported in sensor orientation. Never open a referenced image."""
    try:
        scale = float(limited(root / "scale.txt", 80))
    except FileNotFoundError:
        scale = float(json.loads(limited(root / "scale.json", 4096))["metres_per_unit"])
    check(np.isfinite(scale) and scale > 0)
    valid = np.zeros(count, bool)
    pos = np.zeros((count, 3))
    rot = np.tile([0.0, 0.0, 0.0, 1.0], (count, 1))

    def add(name, values):
        match = re.fullmatch(
            rb"(?:frame_)?([0-9]{1,10})\.(?:jpg|jpeg|png)", name, re.IGNORECASE
        )
        check(match is not None)
        index = int(match[1])
        check(
            index < count
            and not valid[index]
            and np.isfinite(values).all()
            and abs(np.linalg.norm(values[:4]) - 1) < 0.002
        )
        inv = Rotation.from_quat(np.roll(values[:4], -1)).inv()
        pos[index] = -scale * inv.apply(values[4:])
        rot[index] = (inv * tum.FLIP).as_quat()
        valid[index] = True

    try:
        stream = regular(root / "images.bin")
    except FileNotFoundError:
        with regular(root / "images.txt") as stream:
            while line := stream.readline(4097):
                check(len(line) <= 4096)
                if line.startswith(b"#") or not line.strip():
                    continue
                fields = line.split()
                check(len(fields) == 10)
                add(fields[-1], np.array(fields[1:8], float))
                check(len(stream.readline(8000001)) <= 8000000)
    else:
        with stream:
            (n,) = struct.unpack("<Q", stream.read(8))
            check(n <= count)
            for _ in range(n):
                rec = struct.unpack("<I7dI", stream.read(64))
                name = b""
                while (ch := stream.read(1)) != b"\0":
                    check(ch and len(name) < 128)
                    name += ch
                add(name, np.array(rec[1:8]))
                (m,) = struct.unpack("<Q", stream.read(8))
                check(
                    m <= 1000000
                    and stream.seek(m * 24, 1) <= os.fstat(stream.fileno()).st_size
                )
            check(not stream.read(1))
    check(valid.sum() >= 2)
    return pos, Rotation.from_quat(rot), valid


def upright(q):
    # Clockwise pixels give a camera whose +X is old +Y (ARKit y up).
    r = q.as_matrix()
    return int(np.rint(np.arctan2(-r[1, 0], r[1, 1]) / (np.pi / 2))) % 4


def turn_k(k, w, h, turn):
    fx, fy, cx, cy = k[0, 0], k[1, 1], k[0, 2], k[1, 2]
    for _ in range(turn):
        fx, fy, cx, cy, w, h = fy, fx, h - 1 - cy, cx, h, w
    return np.array([fx, fy, cx + 0.5, cy + 0.5]), w, h


def fov(k, w, h):
    return np.degrees(np.arctan(k[2:] / k[:2]) + np.arctan(([w, h] - k[2:]) / k[:2]))


class Crop:
    def __init__(self, k, w, h, turn, anchor=0):
        self.turn = turn
        self.w = w
        self.h = h
        self.all = k
        rotated, width, height = turn_k(k[anchor], w, h, turn)
        self.before = fov(rotated, width, height)
        scale = max(WIDTH / width, HEIGHT / height)
        self.k = rotated * scale
        self.k[2:] -= (np.array([width, height]) * scale - [WIDTH, HEIGHT]) / 2
        self.after = fov(self.k, WIDTH, HEIGHT)
        self.lens = self.k / [WIDTH, HEIGHT, WIDTH, HEIGHT]
        check(
            np.all((self.lens[2:] > 0) & (self.lens[2:] < 1)) and max(self.lens[:2]) < 8
        )

    def apply(self, image, i, size=(WIDTH, HEIGHT), nearest=False):
        a = np.rot90(image, -self.turn)
        ih, iw = a.shape
        src, w, h = turn_k(self.all[i], self.w, self.h, self.turn)
        src *= np.array([iw / w, ih / h] * 2)
        out = self.lens * np.array([*size, *size])
        ratio = src[:2] / out[:2]
        start = src[2:] - out[2:] * ratio
        # The crop can end between rows. Use a low-pass reduction before
        # resampling so a 4K sensor does not alias to a single sampled pixel.
        if not nearest and ratio.min() >= 2:
            factor = int(np.floor(ratio.min()))
            reduced = cv2.resize(
                a, (iw // factor, ih // factor), interpolation=cv2.INTER_AREA
            )
            f = np.array([reduced.shape[1] / iw, reduced.shape[0] / ih])
            start *= f
            ratio *= f
            a = reduced
        matrix = np.c_[np.diag(ratio), start + 0.5 * ratio - 0.5]
        return cv2.warpAffine(
            a,
            matrix,
            size,
            flags=cv2.WARP_INVERSE_MAP
            | (cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR),
        )


def video(path, rows=None, crop=None):
    """Decode just the supplied regular file. Reject broken time or row association."""
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
        "protocol_whitelist;file|format_whitelist;mov"
    )
    frames = []
    stamps = []
    with regular(path) as stream:
        check(stream.read(8)[4:] in (b"ftyp", b"wide", b"moov", b"mdat", b"free"))
        stream.seek(0)
        cap = cv2.VideoCapture(
            f"/proc/self/fd/{stream.fileno()}",
            cv2.CAP_FFMPEG,
            [cv2.CAP_PROP_N_THREADS, 1],
        )
        try:
            check(cap.isOpened())
            if rows is not None:
                cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 0)
            w, h = [
                int(cap.get(prop))
                for prop in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT)
            ]
            check(0 < w * h <= 4096 * 3072)
            if rows is not None:
                check((crop.w, crop.h) == (w, h))
            while cap.grab():
                i = len(stamps)
                t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
                check(
                    i < MAX_FRAMES
                    and t <= MAX_SECONDS
                    and (not stamps or t > stamps[-1])
                )
                if rows is not None:
                    check(i < len(rows) and abs(rows[i]["timestamp"] - t) < 0.005)
                ok, im = cap.retrieve()
                check(ok and im.shape[:2] == (h, w))
                if crop is None:
                    f = max(w, h) * 0.9
                    crop = Crop(
                        np.array(
                            [[[f, 0, (w - 1) / 2], [0, f, (h - 1) / 2], [0, 0, 1]]]
                        ),
                        w,
                        h,
                        0,
                    )
                frames.append(
                    crop.apply(
                        cv2.cvtColor(im, cv2.COLOR_BGR2GRAY),
                        i if rows is not None else 0,
                    )
                )
                stamps.append(t)
        finally:
            cap.release()
    check(len(stamps) >= 3 and (rows is None or len(stamps) == len(rows)))
    return frames, np.array(stamps)


def trajectory(t, p, q, ok, at):
    """No pose interpolation through a limited sample or recording outage."""
    j = np.clip(np.searchsorted(t, at), 1, len(t) - 1)
    precise = abs(t[tum.nearest(t, at)] - at) < 1e-6
    valid = np.where(
        precise,
        ok[tum.nearest(t, at)],
        ok[j] & ok[j - 1] & (t[j] - t[j - 1] < 0.15) & (at >= t[0]) & (at <= t[-1]),
    )
    from scipy.spatial.transform import Slerp

    return (
        np.stack([np.interp(at, t, col) for col in p.T], 1),
        Slerp(t, q)(np.clip(at, t[0], t[-1])),
        valid,
    )
