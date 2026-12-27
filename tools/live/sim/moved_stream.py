"""Procedural stream2 stress inputs. Never read the estimates to construct a frame."""

from dataclasses import dataclass
from fractions import Fraction
from math import cos, pi, sin

import av
import cv2
import numpy as np

from change.floor_pose import wrap, yaw
from change.geometry import Box, render
from change.view import Camera
from sim.figures import Figure
from sim.moved import Trial, trial

FPS = 10
BITRATE = 448000
# The paired clip has two independent keys. The last two clips are negatives.
SCENARIOS = (
    "square-turn",
    "bench-turn",
    "turn",
    "ir-turn",
    "46mm",
    "51mm",
    "58mm",
    "square",
    "clipped",
    "clipped",
    "occluded",
    "occluded",
    "seated",
    "lost",
    "ir",
    "ir",
    "carry",
    "square",
    "pair",
    "jitter",
    "jitter-turn",
)


@dataclass
class Item:
    model: dict
    end: list[float]

    @property
    def start(self) -> list[float]:
        box = self.model["box"]
        return box["center"] + box["rotation"]

    def parts(self, t: float) -> list[Box]:
        # Two seconds of travel with a smooth stop and a small lift while carried.
        u = max(0.0, min(1.0, (t + 2) / 2))
        f = u * u * (3 - 2 * u)
        a = f * wrap(yaw(self.end) - yaw(self.start))
        x, _, z = self.start[:3]
        boxes = []
        for p in self.model["parts"]:
            dx, h, dz = np.subtract(p["pose"][:3], [x, 0, z])
            center = (
                x + f * (self.end[0] - x) + dx * cos(a) + dz * sin(a),
                h + 0.08 * sin(pi * u),
                z + f * (self.end[2] - z) + dz * cos(a) - dx * sin(a),
            )
            boxes.append(Box("chair", center, tuple(p["size"]), p["color"], yaw(p["pose"]) + a))
        return boxes


def target(model: dict, x: float, z: float, a: float) -> Item:
    return Item(model, [x, model["box"]["center"][1], z, 0, sin(a / 2), 0, cos(a / 2)])


class Room:
    def __init__(self, seed: int, index: int, kind: str, *, alternate: bool = False):
        self.kind = kind
        shape = 4 * index + (0 if "square" in kind else 1 if "bench" in kind else 2)
        self.case: Trial = trial(seed, shape)
        cal = self.case.calibration
        self.camera = Camera(cal["pose"], (*cal["intrinsics"][:2], 320, 180))
        model = self.case.model
        box = model["box"]
        x, h, z = box["center"]
        a = yaw([*box["center"], *box["rotation"]])
        self.items = []
        if kind.startswith("jitter"):
            x += 0.015 if kind == "jitter" else 0.03
            a += 0 if kind == "jitter" else 0.05
        elif kind.endswith("turn"):
            a += (pi / 2, -pi / 3, 0.42, pi / 2)[index % 4]
        elif kind.endswith("mm"):
            x += int(kind[:-2]) / 1000
        elif kind == "pair":
            other = trial(seed + 1000, 2).model
            # Move the other model's as-built box, footprint and mesh together.
            dx = 0.92 - other["box"]["center"][0]
            other["box"]["center"][0] += dx
            for p in other["parts"]:
                p["pose"][0] += dx
            for pt in other["footprint"]:
                pt[0] += dx
            for k in (0, 3):
                other["bounds"][k] += dx
            self.items.append(target(other, 0.66, -0.72, -0.8))
            x, z, a = -0.86, 0.68, 0.6
        elif kind == "clipped":
            # Put the box centre on an image edge, on the nearer side of the room.
            z = 1.05
            sign = 1 if self.camera.pose[0] >= 0 else -1
            lo, hi = 0.0, 3.0
            for _ in range(16):
                mid = (lo + hi) / 2
                px = self.camera.project(np.array([[sign * mid, h, z]]))[0][0]
                if 0 <= px < 640:
                    lo = mid
                else:
                    hi = mid
            x = sign * lo
        elif kind != "static":
            rng = np.random.default_rng(seed + 2000 + index)
            x, z, a = rng.uniform(0.38, 0.94), rng.uniform(-0.42, 0.25), rng.uniform(-1.5, 1.5)
            if kind == "seated":
                a = 0.0
        self.items.append(target(model, x, z, a))
        if alternate:
            self.furnish()
        self.before = self.render(-2)
        self.after = self.render(0)

    def furnish(self) -> None:
        # Second layout. Move the fixed shelf across the room, add a side
        # wall, and brace the rear legs of the newly sampled furniture.
        surfaces = self.case.surfaces
        w, _, d = surfaces[0].size
        surfaces[-1:] = [
            Box("wall", (w / 2, 1.5, 0), (0.05, 3, d), 0xBDBFB4),
            Box("shelf", (1.95, 0.58, -1.45), (0.68, 1.16, 0.48), 0x564538),
        ]
        for item in self.items:
            parts = item.model["parts"]
            left, right = parts[2], parts[4]
            midpoint = np.mean([left["pose"][:3], right["pose"][:3]], axis=0)
            midpoint[1] = 0.18
            parts.append(
                {
                    "pose": [*midpoint.tolist(), *item.start[3:]],
                    "size": [item.model["box"]["size"][0] - 0.12, 0.058, 0.05],
                    "color": left["color"],
                }
            )

    def render(self, t: float) -> np.ndarray:
        parts = [p for item in self.items for p in item.parts(t)]
        return render(
            self.case.surfaces + parts, self.camera.pose, 360, intrinsics=self.camera.intrinsics
        )[0]

    def draw(self, t: float) -> np.ndarray:
        if -2 < t < 0:
            # Integrate across a 1/30 s shutter while the object is in flight.
            image = cv2.addWeighted(self.render(t - 1 / 60), 0.5, self.render(t + 1 / 60), 0.5, 0)
        else:
            image = (self.before if t < 0 else self.after).copy()
        if self.kind in ("seated", "occluded", "carry") and -2 < t:
            x, _, z = self.items[0].end[:3]
            leave = {"seated": 6.0, "occluded": 1.0, "carry": -0.5}[self.kind]
            if t < leave + 2:
                walk = max(0.0, t - leave)
                seated = self.kind == "seated" and 0 <= t < leave
                x += 1.65 * walk + (0 if seated else 0.18)
                actor = Figure(image, self.camera, (x, 0, z + (0 if seated else 0.38)))
                actor.person((167, 103, 69), seated=seated, stride=0.17 * sin(8 * t))
        return image


class Stream:
    """In-memory H.264, low latency YUV 4:2:0 with inter prediction and a bounded rate."""

    def __init__(self, seed: int):
        self.rng = np.random.default_rng(seed)
        self.phase = self.rng.uniform(0, 2 * pi)
        y, x = np.indices((360, 640), dtype=np.float32)
        self.glow = 70 * np.exp(-((x - 283) ** 2 + (y - 165) ** 2) / 35000)
        self.glow += 105 * np.exp(-((x - 453) ** 2 + (y - 294) ** 2) / 2800)
        self.encoder = av.CodecContext.create("libx264", "w")
        self.encoder.width, self.encoder.height = 640, 360
        self.encoder.pix_fmt = "yuv420p"
        self.encoder.time_base = Fraction(1, FPS)
        self.encoder.framerate = Fraction(FPS)
        self.encoder.bit_rate = BITRATE
        self.encoder.thread_count = 1
        self.encoder.options = {
            "preset": "veryfast",
            "tune": "zerolatency",
            "x264-params": f"keyint=20:vbv-maxrate={BITRATE // 1000}:vbv-bufsize={BITRATE // 1000}",
        }
        self.decoder = av.CodecContext.create("h264", "r")
        self.decoder.thread_count = 1
        self.frames = self.bits = 0

    def sample(self, image: np.ndarray, t: float, ir: bool) -> np.ndarray:
        dx, dy = self.rng.uniform(-1, 1, 2)
        image = cv2.warpAffine(
            image,
            np.array([[1, 0, dx], [0, 1, dy]], dtype=np.float32),
            (640, 360),
            borderMode=cv2.BORDER_REPLICATE,
        )
        exposure = 1 + 0.11 * sin(0.38 * t + self.phase)
        wb = 0.065 * sin(0.23 * t - self.phase)
        if ir:
            gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
            light = gray.astype(np.float32) * 0.42 + 18 + self.glow
            image = cv2.cvtColor(cv2.convertScaleAbs(light, alpha=exposure), cv2.COLOR_GRAY2RGB)
        else:
            levels = np.arange(256)[:, None] * exposure * [1 + wb, 1, 1 - wb]
            image = cv2.LUT(image, np.clip(levels, 0, 255).astype(np.uint8).reshape(256, 1, 3))
        # Shot noise from photon counts plus independent Gaussian read noise.
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        gain = 2 if ir else 6
        noise = self.rng.poisson(gray.astype(np.float32) * gain) / gain - gray
        noise += self.rng.normal(0, 4 if ir else 2, gray.shape)
        rgb = cv2.add(
            image, cv2.cvtColor(noise.astype(np.float32), cv2.COLOR_GRAY2RGB), dtype=cv2.CV_8U
        )
        frame = av.VideoFrame.from_ndarray(np.asarray(rgb, dtype=np.uint8), format="rgb24")
        frame.pts = self.frames
        packets = self.encoder.encode(frame)
        self.bits += sum(p.size * 8 for p in packets)
        self.frames += 1
        decoded = [out for pkt in packets for out in self.decoder.decode(pkt)]
        assert len(decoded) == 1
        return decoded[0].to_ndarray(format="rgb24")
