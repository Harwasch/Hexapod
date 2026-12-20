"""Simulated textured room and two noisy, compressed fixed sub-streams."""

import argparse
from fractions import Fraction

import av
import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from register.mesh import Mesh
from buildup.geometry import Frame, supported_depth
from register.scan import Scan
from sim.lidar import LENS, reported, returns
from sim.room import look
from register.solve import errors, register
from sim.room import BASE, FACES, FIXED

SIZE = (640, 360)
# Approximate rectified focal lengths for C210 v3's nominal horizontal and vertical FOV.
FX, FY = np.array(SIZE) / (2 * np.tan(np.deg2rad([83.0, 45.0]) / 2))
K = np.array([[FX, 0, 319.5], [0, FY, 179.5], [0, 0, 1]])
DIST = np.array([-0.08, 0.02, 0.0, 0.0, 0.0])


def baseline() -> Mesh:
    """Attach a deterministic multiscale surface pattern to each room object."""
    rng = np.random.default_rng(347)
    tris, uv, textures = [], [], []
    corners = np.array([[0, 0], [255, 0], [255, 255], [0, 255]])
    for i, box in enumerate(BASE):
        rgb = [(box.color >> j) & 255 for j in (16, 8, 0)]
        texture = np.asarray(
            sum(
                cv2.resize(rng.normal(0, 22, (n, n)), (256, 256), interpolation=cv2.INTER_CUBIC)
                for n in (12, 38, 96, 192)
            )
        )
        textures.append(np.clip(rgb + texture[:, :, None], 0, 255).astype(np.uint8))
        for face in FACES:
            for tri in ([0, 1, 2], [0, 2, 3]):
                tris.append(box.vertices()[face[tri]])
                uv.append(corners[tri] + [0, 256 * i])
    return Mesh(np.array(tris), np.array(uv), np.concatenate(textures))


def sensor_image(mesh: Mesh, pose: np.ndarray, scale: int = 2) -> np.ndarray:
    # Pixel centres transform as (x + .5) * scale - .5
    k = K.copy()
    k[:2] *= scale
    k[:2, 2] += (scale - 1) / 2
    return mesh.render(pose, k, (SIZE[0] * scale, SIZE[1] * scale))[0]


def scan_frames(source: Mesh) -> list[Frame]:
    # A phone sweep of the room, with a different lens, resolution and viewpoint.
    frames = []
    rng = np.random.default_rng(902)
    k = np.array([[691.2, 0, 479.5], [0, 691.2, 269.5], [0, 0, 1]])
    for i, x in enumerate((2.74, 1.4, 0.0, -1.4, -2.74)):
        pose = look((x, 2.02, 2.27))
        rgb, z = source.render(np.array(pose), k, (960, 540))
        mm = cv2.resize(z, (80, 60), interpolation=cv2.INTER_NEAREST_EXACT) * 1000
        noisy, _ = returns(mm, rgb, rng)
        jpeg = cv2.imencode(".jpg", rgb, [cv2.IMWRITE_JPEG_QUALITY, 88])[1]
        texture = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)
        assert texture is not None
        frames.append(
            Frame(
                "scan", i, np.array(reported(pose, i * 1.4)), LENS, supported_depth(noisy), texture
            )
        )
    return frames


def reconstruction() -> Scan:
    return Scan(scan_frames(baseline()))


def lighting(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    y, x = np.ogrid[:h, :w]
    shade = 0.72 + 0.24 * x / w + 0.12 * y / h
    return np.clip(image * shade[:, :, None] * [1.05, 1, 0.95] + 4, 0, 255).astype(np.uint8)


def burst(image: np.ndarray, rng: np.random.Generator, *, distort: bool = True) -> list[np.ndarray]:
    sub = lighting(cv2.resize(image, SIZE, interpolation=cv2.INTER_AREA))
    y, x = np.indices(sub.shape[:2], dtype=np.float32)
    lookup = cv2.undistortPoints(np.stack([x, y], axis=-1).reshape(-1, 1, 2), K, DIST, P=K)
    if distort:
        sub = cv2.remap(sub, lookup.reshape(*x.shape, 2), None, cv2.INTER_LINEAR)
    encoder = av.CodecContext.create("libx264", "w")
    decoder = av.CodecContext.create("h264", "r")
    encoder.thread_count = decoder.thread_count = 1
    encoder.width, encoder.height = SIZE
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 15)
    encoder.bit_rate = 512000
    encoder.options = {
        "tune": "zerolatency",
        "preset": "veryfast",
        "maxrate": "512k",
        "bufsize": "512k",
    }
    frames: list[np.ndarray] = []
    gain = rng.uniform(0.85, 1.1)
    for i in range(9):
        gain += (min(1.25, 120 / max(1, sub.mean())) - gain) * 0.25
        noisy = np.clip(gain * sub + rng.normal(0, 4, sub.shape), 0, 255).astype(np.uint8)
        frame = av.VideoFrame.from_ndarray(noisy, format="rgb24")
        frame.pts = i
        for packet in encoder.encode(frame):
            frames.extend(f.to_ndarray(format="rgb24") for f in decoder.decode(packet))
    return frames[-3:]


def seeds(approx: np.ndarray) -> list[np.ndarray]:
    return [
        np.r_[
            approx[:3],
            (Rotation.from_rotvec([0.0, yaw, 0.0]) * Rotation.from_quat(approx[3:])).as_quat(),
        ]
        for yaw in (0.0, -0.12, 0.12)
    ]


def run(trials: int) -> None:
    source = baseline()
    mesh = Scan(scan_frames(source))
    rng = np.random.default_rng(1621)
    all_errors = []
    for index, fixed in enumerate(FIXED):
        truth = np.array(fixed)
        image = sensor_image(source, truth)
        sample = []
        for _ in range(trials):
            start = truth.copy()
            start[:3] += rng.uniform(-0.16, 0.16, 3)
            start[3:] = (
                Rotation.from_euler("xyz", rng.uniform(-5, 5, 3), degrees=True)
                * Rotation.from_quat(start[3:])
            ).as_quat()
            result = register(mesh, burst(image, rng), seeds(start), K, DIST)
            error = errors(result.pose, truth) if result else (float("inf"), float("inf"))
            sample.append(error)
            print(index, "cm, deg", error, "rms", result.residual if result else "lost", flush=True)
        all_errors.extend(sample)
        print("camera", index, "p50/p95", np.percentile(sample, [50, 95], axis=0))
    print("Simulated total p50/p95", np.percentile(all_errors, [50, 95], axis=0))
    if not np.all(np.array(all_errors) < [2, 0.5]):
        raise SystemExit("Pose gate missed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=20)
    run(parser.parse_args().trials)
