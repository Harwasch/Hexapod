"""python -m vision.bench <frames dir>: the vision worker's track on recorded frames, scored.

The folder holds `<ms>.jpg` frames (any size) and, for a score, `truth.json`:
{"<ms>": [16 floats, row-major camera to world, OpenGL axes, metres]}, such as ARKit
poses from an iPhone scan. Frames go through the same keyframe spacing, windows,
Modal class and placement as a live browser camera, with gravity taken from the truth
(a phone's DeviceMotion). It prints one JSON line: windows, GPU seconds and their L4
cost, the window wait (p50/p95), cameras placed, and against the truth the trajectory
error after a similarity fit, the scale error of the live metric guess, and the error of
the last 10 cameras (drift). GPU runs require an explicit LIVE_VISION_APP test deployment.

With `lens.json` ({"k": [fx/w, fy/h, cx/w, cy/h]}, the true lens) and `<ms>.depth.png`
(u16 LiDAR millimetres, any size) beside the frames, `--diagnose` asks every window for
metric depth and splits the scale error into its two causes: the lens the multi-view
model guessed (`focal_ratio`, guessed / true) and the metric network itself
(`metric_ratio`, its metres with the true focal / LiDAR), medians over windows.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import time
from pathlib import Path

import cv2
import numpy as np

from buildup.geometry import Frame
from buildup.worker import Camera, estimated_geometry
from protocol import Packet
from vision.surface import (
    browser_lens,
    clockwise,
    cropped_lens,
    rotated_lens,
    surface,
    upright_crop,
)
from vision.track import Track, camera_up, gl_from_w2c, metric_scale, umeyama
from vision.tsdf import integrate, load_volume, mesh_vertices
from vision.worker import KEY_MS, MODEL_SIDE, OVERLAP, Browser, Key, Remote, Vision, jpeg

L4_DOLLARS_PER_S = 0.000222
PULLS = (0.0, 0.05, 0.1, 0.3, 0.5, 1.0)  # Modal list price, as .github/workflows/modal.yml


class Sink:
    """The room the worker publishes into: keeps every placed pose."""

    def __init__(self) -> None:
        self.local_participant = self
        self.poses: dict[int, np.ndarray] = {}
        self.full: dict[int, tuple[float, ...]] = {}
        self.camera = Camera(scanning=True, color="bt601-video")
        self.frames: list[Frame] = []
        self.collect_depth = False
        self.depths: dict[int, np.ndarray] = {}
        self.folder: Path | None = None
        self.portrait = False
        self.upright = False
        self.first: float | None = None

    def keep(self, ms: int) -> None:
        if self.folder is None:
            return
        image = cv2.imread(str(self.folder / f"{ms}.jpg"))
        if image is None:
            raise ValueError(f"Missing RGB at {ms}")
        if self.portrait:
            image = np.rot90(image, -1)
        elif self.upright:
            image = upright_crop(image)
        h, w = image.shape[:2]
        self.camera.keep(
            ms,
            browser_lens(w, h),
            cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes(),
        )

    async def publish_data(self, data: bytes, *, topic: str, reliable: bool = True) -> None:
        p = Packet.decode(base64.b64decode(json.loads(data)["packet"]))
        if p.kind == "pose":
            self.poses[p.ms] = np.array(p.values[:3])
            self.full[p.ms] = p.values
        if self.folder is not None or self.collect_depth:
            routed = estimated_geometry("worker:vision", data, {"bench"})
            if routed is None:
                raise ValueError("invalid envelope")
            if self.collect_depth:
                if p.kind == "depth":
                    self.depths[p.ms] = np.asarray(p.indices, dtype=np.uint16).reshape(
                        p.height, p.width
                    )
                return
            self.camera.geometry(routed[1])
            if p.kind == "depth":
                frame = self.camera.late("bench", p.ms)
                if frame and self.camera.selector.accept(frame):
                    if self.first is None:
                        frame.patch()
                        self.first = time.monotonic()
                    self.frames.append(frame)


def turn(q: tuple[float, ...]) -> np.ndarray:
    """An x, y, z, w quaternion as a matrix."""
    x, y, z, w = np.array(q) / np.linalg.norm(q)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def gravity_up(c2w: np.ndarray) -> np.ndarray:
    """World +Y in camera axes, as a phone's still accelerometer reports it (screen 0)."""
    up = c2w[:3, :3].T @ np.array([0.0, 1.0, 0.0])
    return camera_up(up, 0)


def diagnosis(
    result: bytes,
    stamps: list[int],
    folder: Path,
    truth_k: list[float],
    truth: dict[int, np.ndarray] | None = None,
    portrait: bool = False,
    upright: bool = False,
) -> list[float]:
    """[focal ratio, metric ratio, depth-vs-pose ratio] for one window: the guessed lens
    over the true one, the network's metres (true lens) over LiDAR, and the metres per
    model unit that depth gives over what the cameras' spacing gives against the truth
    (above 1: scaling the cameras by depth makes the track too big)."""
    with np.load(io.BytesIO(result), allow_pickle=False) as out:
        intrinsics, raw = out["intrinsics"], out.get("metric_raw", None)
        depth, extrinsics, metric = out["depth"], out["extrinsics"], out.get("metric", None)
        size = out.get("metric_size", None)
        h, w = depth.shape[1:]
    units = float("nan")
    known = [i for i, stamp in enumerate(stamps) if truth and stamp in truth]
    if truth and metric is not None and len(known) >= 3:
        model = np.array([gl_from_w2c(extrinsics[i])[:3, 3] for i in known])
        real = np.array([truth[stamps[i]][:3, 3] for i in known])
        resized = np.stack([cv2.resize(m.astype(np.float32), (w, h)) for m in metric])
        by_depth = metric_scale(depth[: len(resized)], resized)
        if by_depth is not None:
            units = by_depth / umeyama(model, real).scale
    focal = [float((k[0, 0] / w / truth_k[0] + k[1, 1] / h / truth_k[1]) / 2) for k in intrinsics]
    ratios = []
    if raw is not None:
        for stamp, r in zip(stamps, raw, strict=False):
            lidar = cv2.imread(str(folder / f"{stamp}.depth.png"), cv2.IMREAD_UNCHANGED)
            if lidar is None:
                continue
            if portrait:
                lidar = np.rot90(lidar, -1)
            elif upright:
                lidar = upright_crop(lidar)
            full_h, full_w = r.shape if size is None else size
            true_focal = (truth_k[0] * full_w + truth_k[1] * full_h) / 2
            metres = cv2.resize(
                r.astype(np.float32) * true_focal / 300,
                (lidar.shape[1], lidar.shape[0]),
                interpolation=cv2.INTER_LINEAR,
            )
            scale = metric_scale(lidar.astype(np.float32) / 1000, metres)
            if scale is not None:
                ratios.append(scale)
    return [
        float(np.median(focal)),
        float(np.median(ratios)) if ratios else float("nan"),
        units,
    ]


async def bench(
    folder: Path,
    remote: Remote,
    limit: int,
    diagnose: bool = False,
    paced: bool = True,
    track: Path | None = None,
    late: float = 0.0,
    portrait: bool = False,
    views: Path | None = None,
    gap: tuple[int, int] | None = None,
    replay: bool = False,
    tsdf: Path | None = None,
    upright: bool = False,
) -> dict[str, object]:
    frames = sorted(folder.glob("*.jpg"), key=lambda p: int(p.stem))
    truth_file = folder / "truth.json"
    truth = (
        {
            int(k): np.array(v, float).reshape(4, 4)
            for k, v in json.loads(truth_file.read_text()).items()
        }
        if truth_file.exists()
        else {}
    )
    if portrait:
        truth = {ms: clockwise(pose) for ms, pose in truth.items()}
    sink = Sink()
    if tsdf is not None:
        sink.collect_depth = True
    elif views is not None:
        sink.folder, sink.portrait, sink.upright = folder, portrait, upright
    waits: list[float] = []

    b = Browser()
    # A bench drives the frame clock itself. Never schedule a concurrent Stop drain.
    b.camera.scanning = True
    lens_file = folder / "lens.json"
    truth_k = json.loads(lens_file.read_text())["k"] if diagnose and lens_file.exists() else None
    if portrait and truth_k:
        truth_k = rotated_lens(truth_k)
    elif upright and truth_k and frames:
        first = cv2.imread(str(frames[0]))
        if first is None:
            raise ValueError("Missing first frame for crop calibration")
        truth_k = cropped_lens(truth_k, first.shape[1], first.shape[0])
    found: list[list[float]] = []
    replies: list[tuple[list[Key], bytes]] = []

    async def timed(jpegs: list[bytes], metric: bool) -> bytes:
        if not jpegs:
            return await remote(jpegs, metric)
        began = time.monotonic()
        try:
            result = await remote(jpegs, metric or truth_k is not None)
        finally:
            waits.append(time.monotonic() - began)
        replies.append((list(sent), result))
        if truth_k is not None:
            found.append(
                diagnosis(result, [k.ms for k in sent], folder, truth_k, truth, portrait, upright)
            )
        return result

    vision = Vision(sink, timed)  # type: ignore[arg-type]
    last, busy_until = -KEY_MS, 0.0
    start_s, held = 0.0, False
    sent: list[Key] = []
    first_s = None
    count = 0
    last_gap = -1
    origin = int(frames[0].stem) if frames else 0
    for path in frames:
        ms = int(path.stem)
        if ms - last < KEY_MS:
            continue
        last = ms
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            continue
        if portrait:
            image = np.rot90(image, -1)
        elif upright:
            image = upright_crop(image)
        b.camera.k = browser_lens(image.shape[1], image.shape[0])
        rgb = image[:, :, ::-1]
        up = gravity_up(truth[ms]) if ms in truth else None
        b.pending.append(Key(ms, jpeg(rgb, MODEL_SIDE), rgb.shape[0] > rgb.shape[1], up))
        # The walk goes on while the GPU works, as it does live: frames up to the reply
        # only queue. `paced` False stops the walk for each window instead.
        if ms < busy_until:
            continue
        if not vision.awake():
            # The worker's own order: the first keyframe wakes the GPU, the walk goes on.
            began = time.monotonic()
            await vision.wake()
            start_s = time.monotonic() - began + late
            busy_until, held = ms + (start_s * 1000 if paced else 0), True
            continue
        if held:
            b.hold()
            held = False
        if not (keys := b.next_window()):
            continue
        if gap and gap[0] <= count < gap[1]:
            # Lose entire replies. Keep the original input windows for exact replay,
            # leaving the next reply with no stamps in common with the placed track.
            b.tail = keys[-OVERLAP:]
            last_gap = ms
            count += 1
            continue
        count += 1
        sent = keys
        for key in keys[len(b.tail) :]:
            sink.keep(key.ms)
        began = time.monotonic()
        result = await timed([k.jpeg for k in keys], True)
        await vision.place("bench", b, keys, result)
        b.tail = keys[-OVERLAP:]
        vision.replied = time.monotonic()
        if first_s is None and sink.first is not None and not replay:
            first_s = round(max(start_s, (ms - origin) / 1000) + sink.first - began, 3)
        if paced:
            busy_until = ms + waits[-1] * 1000
        if len(waits) >= limit:
            break
    out: dict[str, object] = {
        "first_3d_s": first_s,
        "portrait": portrait or upright,
        "keyframes": len(sink.poses),
        "windows": len(waits),
        "start_s": round(start_s, 1),
        "gpu_s": round(sum(waits), 1),
        "dollars": round(sum(waits) * L4_DOLLARS_PER_S, 3),
        "wait_p50_s": round(float(np.percentile(waits, 50)), 2) if waits else None,
        "wait_p95_s": round(float(np.percentile(waits, 95)), 2) if waits else None,
    }
    if upright:
        out["upright_portrait"] = True
    stages = [np.load(io.BytesIO(r), allow_pickle=False).get("seconds", None) for _, r in replies]
    if stages and all(s is not None for s in stages):
        # Inside the GPU function: decode, cameras and depth, metric depth. The rest of
        # the wait is the trip there and back.
        out["stage_p50_s"] = [round(float(v), 2) for v in np.median(np.array(stages), axis=0)]
        out["reply_mb"] = round(float(np.median([len(r) for _, r in replies])) / 1e6, 2)
    if found:
        out["focal_ratio"] = round(float(np.nanmedian([f[0] for f in found])), 3)
        out["metric_ratio"] = round(float(np.nanmedian([f[1] for f in found])), 3)
        out["depth_pose_ratio"] = round(float(np.nanmedian([f[2] for f in found])), 3)
    out |= score(sink.poses, truth)
    if gap:
        out["post_gap"] = sum(t > last_gap for t in sink.poses)
    if views is not None:
        cameras = {}
        for ms, p in sink.full.items():
            m = np.eye(4)
            m[:3, :3] = turn(p[3:7])
            m[:3, 3] = p[:3]
            cameras[ms] = m
        xyz = None
        if tsdf is not None:
            if b.camera.k is None:
                raise ValueError("No browser lens")
            volume = load_volume(tsdf)
            count, turned = integrate(volume, cameras, sink.depths, b.camera.k)
            out.update(tsdf_frames=count, rotated_grids=turned)
            xyz = mesh_vertices(volume)
        out |= surface(folder, truth, cameras, sink.frames, portrait, views, xyz, upright)
    if replay:
        out.update(gpu_s=0, dollars=0, start_s=None, wait_p50_s=None, wait_p95_s=None)
    if track is not None:
        # As the API hands a finished recording's build its live track.
        rows = []
        for ms, p in sorted(sink.full.items()):
            c2w = np.eye(4)
            c2w[:3, :3] = turn(p[3:7])
            c2w[:3, 3] = p[:3]
            rows.append({"ms": ms, "c2w": c2w.ravel().tolist()})
        track.write_text(json.dumps(rows))
    # The same GPU replies placed with other pulls toward each window's metric depth
    # (0: chained through the overlap from the first window, 1: each window's own).
    # Each with the turn from the cameras' orientations (the default) and from centres.
    if views is not None or gap:
        return out
    for turns in (True, False):
        for pull in PULLS:
            sink_pull, again = Sink(), Browser(track=Track(pull=pull, turns=turns))
            for keys, result in replies:
                await Vision(sink_pull, timed).place("bench", again, keys, result)  # type: ignore[arg-type]
            out[f"{'turns' if turns else 'centres'}_pull_{pull:g}"] = score(sink_pull.poses, truth)
    return out


def score(poses: dict[int, np.ndarray], truth: dict[int, np.ndarray]) -> dict[str, object]:
    shared = sorted(ms for ms in poses if ms in truth)
    if len(shared) < 3:
        return {}
    est = np.array([poses[ms] for ms in shared])
    real = np.array([truth[ms][:3, 3] for ms in shared])
    sim = umeyama(est, real)
    fitted = (sim.scale * (sim.rotation @ est.T)).T + sim.translation
    errors = np.linalg.norm(fitted - real, axis=1)
    walked = float(np.sum(np.linalg.norm(np.diff(real, axis=0), axis=1)))
    return {
        "walk_m": round(walked, 2),
        "ate_rmse_cm": round(float(np.sqrt(np.mean(errors**2))) * 100, 1),
        "last10_cm": round(float(np.mean(errors[-10:])) * 100, 1),
        # The live guess is metres already. Positive: the track is too big.
        "scale_error_pct": round((1 / sim.scale - 1) * 100, 1),
        # Free of the fit: the track's own walk over the true walk, over 10-camera spans
        # (a jittery track reads long, so read it beside the error).
        "span_ratio": round(float(np.median(spans(est, real))), 3),
    }


def spans(est: np.ndarray, real: np.ndarray, n: int = 10) -> list[float]:
    out = []
    for a in range(0, len(est) - n, n // 2):
        true = float(np.linalg.norm(real[a + n] - real[a]))
        if true > 0.2:
            out.append(float(np.linalg.norm(est[a + n] - est[a])) / true)
    return out or [float("nan")]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("frames", type=Path)
    parser.add_argument("--windows", type=int, default=60, help="stop after this many")
    parser.add_argument("--diagnose", action="store_true", help="split the scale error")
    parser.add_argument("--pause", action="store_true", help="stop the walk during GPU waits")
    parser.add_argument(
        "--rays", action="store_true", help="cameras from the ray head, not the decoder"
    )
    parser.add_argument("--late", type=float, default=0, help="a GPU start this much longer, s")
    parser.add_argument("--save", type=Path, help="keep the GPU's replies here")
    parser.add_argument("--replay", type=Path, help="use replies kept by --save, no GPU")
    parser.add_argument("--track", type=Path, help="write the live track here, as JSON")
    orientation = parser.add_mutually_exclusive_group()
    orientation.add_argument(
        "--portrait", action="store_true", help="rotate the whole frame clockwise"
    )
    orientation.add_argument(
        "--upright-portrait",
        action="store_true",
        help="centred 9:16 crop without rotating the camera",
    )
    parser.add_argument("--views", type=Path, help="score live patches and write two fixed views")
    parser.add_argument(
        "--gap", nargs=2, type=int, metavar=("START", "END"), help="drop windows [start,end)"
    )
    parser.add_argument(
        "--tsdf",
        type=Path,
        help="score a local release buildup/fusion.py with --views and --replay",
    )
    args = parser.parse_args()
    if args.tsdf and (not args.replay or not args.views):
        parser.error("--tsdf requires --replay and --views")

    async def run() -> None:
        if args.replay is None:
            import modal

            app = os.environ.get("LIVE_VISION_APP", "")
            if not app.startswith("worldops-live-vision-test-"):
                parser.error(
                    "set LIVE_VISION_APP to a dedicated worldops-live-vision-test-... deployment"
                )
            cls = modal.Cls.from_name(app, "Vision")()
        if args.save is not None:
            args.save.mkdir(parents=True, exist_ok=True)

        async def remote(jpegs: list[bytes], metric: bool) -> bytes:
            # The same frames are the same window, whatever order they are asked in.
            name = hashlib.sha256(b"".join(jpegs)).hexdigest()[:24] + ".npz"
            if args.replay is not None:
                return (args.replay / name).read_bytes() if jpegs else b""
            result: bytes = await cls.window.remote.aio(jpegs, metric, args.rays)
            if args.save is not None and jpegs:
                (args.save / name).write_bytes(result)
            return result

        print(
            json.dumps(
                await bench(
                    args.frames,
                    remote,
                    args.windows,
                    args.diagnose,
                    not args.pause,
                    args.track,
                    args.late,
                    args.portrait,
                    args.views,
                    tuple(args.gap) if args.gap else None,
                    args.replay is not None,
                    args.tsdf,
                    args.upright_portrait,
                )
            )
        )

    asyncio.run(run())


if __name__ == "__main__":
    main()
