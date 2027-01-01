"""Generate an artificial, sideways app capture. All geometry is invented."""

import json
import struct
import subprocess
import zlib
from pathlib import Path

import cv2
import imageio_ffmpeg
import numpy as np
from scipy.spatial.transform import Rotation


def pack(a, mask=False):
    h, w = a.shape
    header = struct.pack(
        "<4sBBBBHH", b"HXDP", 1, 2 if mask else 1, 0 if mask else 1, 0, w, h
    )
    data = a.astype("u1" if mask else "<f4").view("u1").reshape(h * w, -1).T.tobytes()
    return header + zlib.compress(data, level=5, wbits=-15)


def make(folder, n=105, planted=True, large=False):
    folder = Path(folder)
    folder.mkdir(mode=0o700)
    rng = np.random.default_rng(73)
    texture = cv2.GaussianBlur(
        rng.integers(20, 235, (1200, 1600), dtype=np.uint8), (3, 3), 0
    )
    for _ in range(2100):
        x, y = rng.integers(0, 1600), rng.integers(0, 1200)
        cv2.rectangle(
            texture,
            (x, y),
            (x + int(rng.integers(2, 28)), y + int(rng.integers(2, 27))),
            int(rng.integers(20, 230)),
            -1,
        )
    # The horizontal image is stored rotated CCW. +X in the saved camera points up.
    q = Rotation.from_euler("z", -90, degrees=True).as_matrix()

    def render(w, h, centre, colour):
        y, x = np.indices((h, w), dtype=np.float32)
        u, v = (x + 0.5 - w * 0.49) / (w * 1.12), (y + 0.5 - h * 0.51) / (h * 0.64)
        z = np.full_like(x, 2.4)
        for a, b, d, height in [
            (-0.60, -0.26, 1.55, 0.30),
            (0.26, 0.60, 1.35, 0.37),
            (-0.04, 0.04, 1.0, 0.22),
        ]:
            z[(u * d + centre > a) & (u * d + centre < b) & (abs(v * d) < height)] = d
        z = np.minimum(z, 0.62 / np.maximum(v, 0.01))
        if not colour:
            return np.ascontiguousarray(np.rot90(z))
        grey = cv2.remap(
            texture,
            (u * z + centre) * 320 + 800,
            (v * z) * 320 + 600,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT,
        )
        return np.ascontiguousarray(np.rot90(grey))

    w, h = (3840, 2160) if large else (960, 540)
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-s",
        f"{w}x{h}",
        "-r",
        "15",
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx265",
        "-tag:v",
        "hvc1",
        "-x265-params",
        "pools=none:frame-threads=1:bframes=0:log-level=error",
        "-threads",
        "2",
        "-filter_threads",
        "1",
        "-preset",
        "ultrafast",
        "-crf",
        "14",
        "-pix_fmt",
        "yuv420p",
        "-video_track_timescale",
        "90000",
        str(folder / "encoded.mov"),
    ]
    with (
        subprocess.Popen(cmd, stdin=subprocess.PIPE) as writer,
        (folder / "frames.jsonl").open("w") as log,
    ):
        with writer.stdin:
            for i in range(n):
                t = i / 15
                centre = float(0.28 * np.sin(t * 1.7))
                im = render(540, 960, centre, True)
                writer.stdin.write(
                    cv2.resize(im, (w, h), interpolation=cv2.INTER_LINEAR).tobytes()
                )
                z = render(144, 256, centre, False)
                mask = np.full(z.shape, 2, "u1")
                mask[:, :3] = 1
                if planted and t >= 3.6:
                    z *= 0.68
                base = f"depth_{i:08d}"
                half = i % 7 == 0
                name = base + (".f16" if half else ".f32z")
                confidence = base + (".u8" if half else ".u8z")
                (folder / name).write_bytes(
                    z.astype("<f2").tobytes() if half else pack(z)
                )
                (folder / confidence).write_bytes(
                    mask.tobytes() if half else pack(mask, True)
                )
                pose = np.eye(4)
                pose[:3, :3] = q
                pose[:3, 3] = [centre + (0.52 if planted and t >= 4.4 else 0), 0.62, 0]
                k = [w * 0.64, 0, w * 0.51 - 0.5, 0, h * 1.12, h * 0.51 - 0.5, 0, 0, 1]
                row = {
                    "index": i,
                    "timestamp": t,
                    "intrinsics": k,
                    "transform": pose.ravel().tolist(),
                    "imageWidth": w,
                    "imageHeight": h,
                    "trackingState": "limited:initializing" if i == 12 else "normal",
                    "exposureDurationS": 1 / 120,
                    "depth": {
                        "width": 256,
                        "height": 144,
                        "file": name,
                        "confidence": confidence,
                    },
                }
                print(json.dumps(row), file=log)
        if writer.wait():
            raise ValueError("encoder")
    # The app stores sensor pixels unchanged and sets the MOV display
    # transform. Use a lossless remux so this tests double rotation too.
    subprocess.run(
        [
            cmd[0],
            "-loglevel",
            "error",
            "-display_rotation",
            "-90",
            "-noautorotate",
            "-i",
            str(folder / "encoded.mov"),
            "-c",
            "copy",
            str(folder / "rgb.mov"),
        ],
        check=True,
    )
    (folder / "encoded.mov").unlink()
    (folder / "manifest.json").write_text(
        json.dumps({"frameLog": "frames.jsonl", "frameCount": n})
    )
    (folder / "capture-info.json").write_text("{}")
    for name in ("session.json", "location.jsonl"):
        (folder / name).write_text("PRIVATE_CANARY")


def perfect(folder, n=105):
    """Independent, scaled sensor model for the invented orbit, without the jump."""
    folder = Path(folder)
    folder.mkdir(mode=0o700)
    (folder / "scale.txt").write_text("2")
    view = (
        Rotation.from_euler("z", -90, degrees=True)
        * Rotation.from_euler("x", 180, degrees=True)
    ).inv()
    with (folder / "images.txt").open("x") as out:
        for i in range(n):
            centre = [0.28 * np.sin(i / 15 * 1.7), 0.62, 0.0]
            print(
                i + 1,
                *np.roll(view.as_quat(), 1),
                *(-view.apply(centre) / 2),
                1,
                f"frame_{i:08d}.png",
                file=out,
            )
            print(file=out)


if __name__ == "__main__":
    import sys

    cv2.setNumThreads(1)
    make(sys.argv[1], large="--large" in sys.argv, planted="--clean" not in sys.argv)
    if "--poses" in sys.argv:
        perfect(sys.argv[sys.argv.index("--poses") + 1])
