"""Offline T2 and H.264 placement fixtures. Only synthetic and public inputs."""

import argparse
import tarfile
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from buildup.places import unpack
from register.automatic import lens
from register.burst import Burst
from register.mesh import Mesh
from sim.holdout import layout
from sim.lidar import LENS, reported, returns
from sim.room import Box, look
from sim.tapo import baseline

DATA = Path.home() / ".cache/tapo-bridge-tools/place-data"
DEVELOPMENT = (7583, 9019, 9726, 6152)
FINAL = (3417, 2604)
PUBLIC = ("room", "plant")
TEST_VIEWS = (113, 324, 530)
REAL = (146, 358, 477)


def room(seed: int, after: bool) -> Mesh:
    boxes = layout(seed)
    for i, b in enumerate(boxes):
        if after and b.name == "chair":
            boxes[i] = replace(b, center=tuple(np.add(b.center, [-0.7, 0, 0.4]).tolist()))
        if after and b.name == "book" and b.center[2] > -1:
            boxes[i] = replace(b, center=tuple(np.add(b.center, [0.45, 0, 0.18]).tolist()))
    boxes.extend(
        [
            Box("wall", (3.5, 1.45, 0), (0.08, 2.9, 5.6), 0xE0D9D4),
            Box("wall", (0, 1.45, 2.8), (7, 2.9, 0.08), 0xEEEAE2),
            Box("window", (-3.4, 1.7, -1.55), (0.12, 1.8, 2.1), 0xFAFAFF),
            Box("fire", (0.7, 0.62, -2.57), (1.12, 1.24, 0.36), 0x644836),
            Box("keys", (3.15, 0.94, 0.1), (0.53, 0.16, 1.63), 0xCCCECC),
            Box("lamp", (0.17, 1.59, -2.32), (0.4, 0.45, 0.38), 0xFFBF68),
            Box("seat", (2.36, 0.51, -0.64), (1, 0.85, 0.96), 0x377552),
            Box("seat", (2.36, 0.96, -1.04), (1, 0.75, 0.28), 0x285439),
            Box("seat", (-2.75, 0.55, -0.16), (0.89, 0.99, 1), 0x457544),
        ]
    )
    for i in range(4):
        boxes.append(
            Box(
                "mask",
                (0.28 + 0.24 * i, 2.12 + 0.13 * (i % 2), -2.69),
                (0.19, 0.32, 0.08),
                0x8D5430,
            )
        )
        boxes.append(
            Box(
                "tree",
                (-2.76, 0.49 + 0.46 * i, -1.19),
                (1.1 - 0.22 * i, 0.57, 1.1 - 0.22 * i),
                0x175724,
                0.15 * i,
            )
        )
    if seed in FINAL:
        # Different furniture arrangement and decorative landmarks in both visits.
        offset = {
            "tree": (0.35, 0, 0.6),
            "seat": (0.23, 0, 0.52),
            "fire": (-0.38, 0, 0.09),
            "lamp": (0.67, 0.12, 0),
            "mask": (-0.43, -0.27, 0),
            "sofa": (0.35, 0, 0),
            "cushion": (0.35, 0, 0),
        }
        boxes = [
            replace(b, center=tuple(np.add(b.center, offset.get(b.name, 0)).tolist()))
            for b in boxes
        ]
    mesh = baseline(seed, boxes=boxes)
    rng = np.random.default_rng(seed)
    for b, t in zip(boxes, mesh.texture.reshape(-1, 256, 256, 3), strict=True):
        if seed % 2 == 0:
            t[:] = 0.22 * t + 0.78 * t.mean((0, 1))
        if b.name == "wall":
            t[:] = t.mean((0, 1))
        if b.name == "floor":
            t[:] = np.tile(t[:32, :32], (8, 8, 1))
            t[::32] = t[:, ::32] = 70
        if b.name == "keys":
            t[:] = 225
            t[:, ::8] = 20
            t[:110, ::16] = 20
        if b.name == "window":
            t[:] = 249
            t[::16] = 160
            leaves = np.random.default_rng(seed + int(after))
            for p in leaves.integers(0, 256, (150, 2)):
                cv2.circle(t, tuple(p), 7, (151, 205, 130), -1)
        if b.name in ("tree", "mask", "art", "fire", "seat", "rug"):
            for x, y, r in rng.integers(2, 254, (75, 3)):
                cv2.circle(
                    t,
                    (int(x), int(y)),
                    int(3 + r % 11),
                    (244, 200, 130) if r % 2 else (29, 28, 25),
                    -1,
                )
    return mesh


def sweep(seed: int, reverse: bool) -> list[Frame]:
    source = room(seed, False)
    rng = np.random.default_rng(seed)
    frames = []
    shared = range(6, 14) if seed % 2 else (7, 11, 12)
    for i in range(20):
        x = 2.5 * np.sin(i * 0.32)
        eye = (x, 1.55 + 0.15 * np.cos(i), -2.58 if reverse else 2.19)
        # Most photos face the side walls. A short pass faces the feature wall.
        target = (
            (0.25, 1.1, 1.9)
            if reverse
            else ((x * 0.4, 1.08, -1.35) if i in shared else (np.copysign(3.45, x), 1.2, 1.14))
        )
        pose = look(eye, target)
        k = lens(691.2, 691.2, (960, 540))
        rgb, z = source.render(np.array(pose), k, (960, 540))
        depth, _ = returns(
            cv2.resize(z, (160, 120), interpolation=cv2.INTER_NEAREST_EXACT) * 1000, rgb, rng
        )
        depth[:, :6] = 0
        depth[:, -5:] = (depth[:, -5:] * np.linspace(1.04, 1.3, 5)).astype(np.uint16)
        if reverse:
            depth[78:, :] = 0
        depth[45:58, 74:86] = 0
        rgb = np.clip(rgb * [1.16, 1, 0.83] + 9, 0, 255).astype(np.uint8)
        frames.append(Frame("scan", i, np.array(reported(pose, i * 0.54)), LENS, depth, rgb))
    return frames


def wide(mesh: Mesh, pose: np.ndarray, side: int, high: bool) -> np.ndarray:
    scale = 3.6 if high else 2.0
    w, h = (2304, 1296) if high else (1280, 720)
    k = lens((247 if side < 0 else 287) * scale, (247 if side < 0 else 287) * scale, (w, h))
    k[:2, 2] += np.array([4, -3]) * scale
    # Overscan before inverse distortion so the periphery contains actual scene rays.
    full = k.copy()
    full[:2, 2] += [w // 4, h // 4]
    rgb = mesh.render(pose, full, (w * 3 // 2, h * 3 // 2))[0]
    uv: np.ndarray = np.indices((h, w), dtype=np.float32)[::-1].transpose(1, 2, 0).copy()
    uv = cv2.undistortPoints(
        uv.reshape(-1, 1, 2), k, np.array([-0.135, 0.025, 0.0006, -0.0004, 0]), P=full
    )
    return cv2.remap(rgb, uv.reshape(h, w, 2), None, cv2.INTER_LINEAR)


def video(image: np.ndarray, seed: int, mode: str, *, wind: bool = False) -> tuple[np.ndarray, ...]:
    rng = np.random.default_rng(seed)
    high = mode == "main"
    w, h = (2304, 1296) if high else (640, 360)
    rgb = cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA)
    moving = (rgb[:, :, 1] > 180) & (rgb[:, :, 0] < 180) & (rgb[:, :, 2] < 160)
    night = mode == "ir"
    if night:
        y, x = np.ogrid[:h, :w]
        lamp = 1.23 - 0.68 * ((x / w - 0.5) ** 2 + (y / h - 0.5) ** 2) * 2
        mono = np.clip((rgb @ [0.63, 0.27, 0.10]) * lamp + 6, 0, 255).astype(np.uint8)
        rgb = cv2.cvtColor(mono, cv2.COLOR_GRAY2RGB)
    else:
        rgb = np.clip(rgb * [0.81, 0.91, 1.12], 0, 255).astype(np.uint8)
    encoder = av.CodecContext.create("libx264", "w")
    decoder = av.CodecContext.create("h264", "r")
    encoder.width, encoder.height = w, h
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 15)
    encoder.thread_count = decoder.thread_count = 1
    rate = 2400 if high else 448
    encoder.bit_rate = rate * 1000
    encoder.options = {
        "tune": "zerolatency",
        "preset": "veryfast",
        "maxrate": f"{rate}k",
        "bufsize": f"{rate}k",
    }
    burst = Burst()
    for n in range(30):
        noise = rng.normal(0, 7 if night else 3, (h, w)).astype(np.int16)
        pixels = np.clip(rgb + noise[:, :, None], 0, 255).astype(np.uint8)
        if wind:
            # Bright outdoor foliage changes under the fixed blinds.
            shift = round(0.006 * w * np.sin(n / 5))
            pixels[moving] = 245
            dest = np.roll(moving, shift, axis=1)
            pixels[dest] = rgb[moving]
        overlay(pixels, n)
        frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
        frame.pts = n
        for packet in encoder.encode(frame):
            for f in decoder.decode(packet):
                burst.add(f.to_ndarray(format="rgb24"), n * 67)
    fused = burst.take(2010)
    assert fused and fused[1] == 30
    return (fused[0], *burst.endpoints())


def overlay(image: np.ndarray, n: int) -> None:
    w = image.shape[1]
    s = w / 640
    for text, y in [(f"2026-10-02 16:42:0{n // 15}", 24), ("tapo", 350)]:
        for color, thick in [(0, 3), (255, 1)]:
            cv2.putText(
                image,
                text,
                (round(9 * s), round(y * s)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.52 * s,
                (color,) * 3,
                round(thick * s),
                cv2.LINE_AA,
            )


def public_files(scene: str, folder: Path, names: set[str]) -> None:
    # Stream only selected public files. Do not extract arbitrary tar paths.
    with tarfile.open(DATA / f"{scene}.tgz", "r|gz") as archive:
        for member in archive:
            name = member.name.removeprefix(folder.name + "/")
            if name not in names or not member.isfile():
                continue
            if not name.endswith(".txt") and (
                Path(name).parent.as_posix() not in ("rgb", "depth") or not name.endswith(".png")
            ):
                raise ValueError("Unexpected public frame")
            target = folder / name
            if target.resolve().parent not in (folder, folder / "depth", folder / "rgb"):
                raise ValueError("Unexpected public path")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            assert source and member.size < 4_000_000
            target.write_bytes(source.read())
            names.remove(name)
            if not names:
                return
    raise ValueError("Missing public sample")


def tum_frame(folder: Path, i: int) -> Frame:
    gt = np.loadtxt(folder / "groundtruth.txt")
    rgb = np.loadtxt(folder / "rgb.txt", dtype=str)
    depth = np.loadtxt(folder / "depth.txt", dtype=str)

    stamp = float(rgb[i, 0])
    _, *xyz = gt[np.argmin(abs(gt[:, 0] - stamp))]
    q = Rotation.from_quat(xyz[3:]).as_matrix() * [1, -1, -1]
    pose = np.r_[xyz[:3], Rotation.from_matrix(q).as_quat()]
    bgr = cv2.imread(str(folder / rgb[i, 1]))
    assert bgr is not None
    color = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    index = np.argmin(abs(depth[:, 0].astype(float) - stamp))
    z = cv2.imread(str(folder / depth[index, 1]), cv2.IMREAD_UNCHANGED)
    assert z is not None
    mm = cv2.resize(z, (160, 120), interpolation=cv2.INTER_NEAREST_EXACT) / 5
    return Frame(
        "scan", i, pose, np.array([525 / 640, 525 / 480, 0.5, 0.5]), mm.astype(np.uint16), color
    )


def tum(scene: str = "desk") -> None:
    folder = DATA / f"rgbd_dataset_freiburg1_{scene}"
    if scene in PUBLIC:
        public_files(scene, folder, {"groundtruth.txt", "rgb.txt", "depth.txt"})
    rgb = np.loadtxt(folder / "rgb.txt", dtype=str)
    depth = np.loadtxt(folder / "depth.txt", dtype=str)
    held = REAL if scene == "desk" else TEST_VIEWS
    indices = [i for i in range(30, 600, 23) if min(abs(i - j) for j in held) > 22]
    if scene in PUBLIC:
        files = set()
        for i in [*indices, *held]:
            files.add(str(rgb[i, 1]))
            j = np.argmin(abs(depth[:, 0].astype(float) - float(rgb[i, 0])))
            files.add(str(depth[j, 1]))
        public_files(scene, folder, files)
    save(scene, [tum_frame(folder, i) for i in indices])
    for i in held:
        fixed = tum_frame(folder, i)
        capture(
            f"{scene}-{i}",
            fixed.pose,
            video(fixed.rgb[60:420], i if scene == "desk" else i + 8100, "desk"),
        )


def save(name: str, frames: list[Frame]) -> None:
    np.savez(
        DATA / f"{name}.npz",
        allow_pickle=False,
        poses=np.array([f.pose for f in frames]),
        **{str(i): np.frombuffer(f.patch(), np.uint8) for i, f in enumerate(frames)},
    )


def capture(name: str, truth: np.ndarray, samples: tuple[np.ndarray, ...]) -> None:
    np.savez(DATA / f"{name}.npz", truth=truth, samples=np.stack(samples))


def load(name: str) -> tuple[list[Frame], np.ndarray, np.ndarray]:
    scan_name = name.split("!")[0].split("-")[0]
    name = name.split("!")[-1]
    with np.load(DATA / f"{scan_name}.npz") as scan:
        frames = [
            unpack({"pose": pose, "evidenceRefs": ["scan"]}, scan[str(i)].tobytes())
            for i, pose in enumerate(scan["poses"])
        ]
    with np.load(DATA / f"{name}.npz") as query:
        return frames, query["truth"], query["samples"]


def cases() -> list[str]:
    names: list[str] = []
    for seed in DEVELOPMENT:
        for side in (-1, 1):
            names.extend(f"{seed}-{side + 1}-{mode}" for mode in ("day", "main", "ir"))
        names.append(f"reverse{seed}-sofa")
    names.extend(f"desk-{i}" for i in REAL)
    return names


def final_cases() -> list[str]:
    names: list[str] = []
    for seed in FINAL:
        names.extend(f"{seed}-{side}-{mode}" for side in (0, 2) for mode in ("day", "main", "ir"))
        names.append(f"reverse{seed}-sofa")
    names.extend(f"{scene}-{index}" for scene in PUBLIC for index in TEST_VIEWS)
    # Scan ! foreign query. Similar layout and repeated decor, then unrelated scenes.
    return names + ["3417!2604-0-day", "2604!3417-2-ir", "3417!plant-324", "room!2604-2-main"]


def generate(seed: int) -> None:
    save(str(seed), sweep(seed, False))
    save(f"reverse{seed}", sweep(seed, True))
    mesh = room(seed, True)
    for side in (-1, 1):
        pose = np.array(
            look(
                (side * (1.2 + seed % 8 * 0.16), 2.64 + seed % 4 * 0.06, 2.53), (0.05, 0.91, -1.16)
            )
        )
        if seed in FINAL:
            pose = np.array(
                look(
                    (side * (1.85 + 0.14 * (seed % 5)), 2.57 + 0.11 * (seed % 4), 2.63),
                    (-0.34, 0.84, -0.73),
                )
            )
        day = wide(mesh, pose, side, False)
        for mode in ("day", "ir", "main"):
            image = wide(mesh, pose, side, True) if mode == "main" else day
            capture(
                f"{seed}-{side + 1}-{mode}",
                pose,
                video(image, seed + side, mode, wind=seed in FINAL),
            )
    front = np.array(look((-1.6, 2.76, 2.49), (-1.05, 0.6, -1.48)))
    if seed in FINAL:
        front = np.array(look((-1.2, 2.53 + 0.09 * (seed % 5), 2.61), (-0.75, 0.71, -1.34)))
    capture(f"reverse{seed}-sofa", front, video(wide(mesh, front, -1, False), seed, "day"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("set", choices=["development", "desk", "final"])
    args = parser.parse_args()
    if args.set == "final":
        for public in PUBLIC:
            tum(public)
        for room_id in FINAL:
            generate(room_id)
    elif args.set == "desk":
        tum()
    else:
        for room_id in DEVELOPMENT:
            generate(room_id)
