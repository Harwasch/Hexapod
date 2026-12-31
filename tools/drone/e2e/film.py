"""Offline edit. Phone controls are the web rehearsal, all geometry is measured."""

import json
import math
import sys
from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
from scipy.spatial.transform import Rotation
from score import load_run

cv2.setNumThreads(1)
HERE = Path(__file__).resolve().parent
FONT = HERE.parents[2] / "apps/ios/App/Drone/Fonts/InstrumentSans-SemiBold.ttf"
INK, MUTE, LIVE = "#f5f4f0", "#a7aca8", "#3fd0c9"


@lru_cache
def font(size):
    return ImageFont.truetype(str(FONT), size)


@lru_cache(maxsize=16)
def still(path):
    if path.suffix == ".hevc":
        codec = av.CodecContext.create("hevc", "r")
        codec.thread_count = 1
        (pic,) = codec.decode(av.Packet(path.read_bytes()))
        return pic.to_image()
    return Image.open(path).copy()


@lru_cache
def mask(w, h, r):
    m = Image.new("L", (w, h))
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), r, 255)
    return m


def panel(dst, src, x, y, w, h, r=20):
    dst.paste(
        ImageOps.fit(src, (w, h), method=Image.Resampling.BILINEAR),
        (x, y),
        mask(w, h, r),
    )


class Edit:
    def __init__(self, root):
        self.root = root
        self.map = lru_cache(maxsize=5)(self.map)
        self.outline = lru_cache(maxsize=1)(self.outline)
        self.slots = lru_cache(maxsize=100)(self.slots)
        self.place = json.loads((root / "place.json").read_text())
        self.title = "Home" if self.place["site"] == "home" else "Oak Bench Ranch"
        self.spin = sorted(root.glob("spin-*.jpg"))
        self.times = json.loads((root / "web/times.json").read_text())
        self.points = np.load(root / "spin.npy")
        self.legs = []
        self.samples = []
        self.questions = []
        self.screens = []
        for i in range(2):
            timeline, samples = load_run(root / str(i))
            frames = [row for row in timeline if "id" in row]
            self.legs.append(frames)
            self.screens.append(
                json.loads((root / "phone" / f"{i}-screens.json").read_text())
            )
            self.samples.append({s["id"]: s for s in samples})
            self.questions.append(next((s for s in samples if s.get("question")), None))
        self.origin = np.array(self.legs[0][0]["body"]["position"])
        self.base = Image.new("RGB", (1920, 1080), "#0e0f0f")
        draw = ImageDraw.Draw(self.base)
        draw.text((60, 35), self.title, font=font(42), fill=INK)
        draw.rounded_rectangle((1668, 36, 1860, 85), 24, fill="#2d3030")
        draw.text((1764, 60), "Simulated", font=font(25), anchor="mm", fill=INK)
        draw.line((60, 103, 1860, 103), "#2d3030", 2)

    def map(self, n):
        p = self.points
        p = p[(p[:, 6] <= n) & (p[:, 1] < self.origin[1] + 2.2)]
        pixels = np.int32(
            np.round(np.array([492, 164]) + 66 * (p[:, [0, 2]] - self.origin[[0, 2]]))
        )
        valid = (
            (pixels[:, 0] >= 0)
            & (pixels[:, 0] < 984)
            & (pixels[:, 1] >= 0)
            & (pixels[:, 1] < 328)
        )
        xx, yy = pixels[valid].T
        cloud = np.zeros((328, 984, 3), np.uint8)
        cloud[yy, xx] = np.clip(p[valid, 3:6] * 195, 0, 255).astype("uint8")
        canvas = Image.fromarray(
            np.maximum(
                cv2.dilate(cloud, np.ones((2, 2), np.uint8)), np.uint8([22, 25, 25])
            )
        )
        d = ImageDraw.Draw(canvas, "RGBA")
        for x in range(30, 984, 66):
            d.line((x, 0, x, 328), (255, 255, 255, 14))
        for y in range(32, 328, 66):
            d.line((0, y, 984, y), (255, 255, 255, 14))
        d.text((24, 39), "1 m", font=font(18), fill=MUTE)
        d.line((24, 68, 90, 68), INK, 2)
        return canvas

    def outline(self):
        lot = np.array(self.place["request"]["candidates"][0]["outline"])
        selected = self.place["proposal"]["scan"][0]["outline"]
        centre = (lot.min(0) + lot.max(0)) / 2
        scale = min(392 / np.ptp(lot[:, 0]), 453 / np.ptp(lot[:, 1]))

        def plot(outline):
            return [
                tuple(p) for p in (np.asarray(outline) - centre) * scale + [246, 523]
            ]

        background = Image.new("RGB", (492, 1065), "#151919")
        d = ImageDraw.Draw(background, "RGBA")
        for n in range(0, 1100, 40):
            d.line((n, 0, n, 1065), (240, 252, 253, 14))
            d.line((0, n, 492, n), (240, 252, 253, 14))
        d.polygon(plot(lot), fill="#212526", outline=MUTE, width=2)
        d.polygon(plot(selected), fill=(63, 208, 201, 45), outline=LIVE, width=4)
        d.ellipse([v + r for r in [-8, 8] for v in plot([self.origin[[0, 2]]])[0]], INK)
        return background

    def slots(self, name):
        return json.loads((self.root / "phone" / (name + ".json")).read_text())

    def frame(self, t):
        output = self.base.copy()
        draw = ImageDraw.Draw(output)
        i = 0 if t < 34 else 1
        folder = self.root / str(i)
        seconds = t - 12 if not i else t - 37
        u = max(0, min(seconds / 20, 1))
        frames = self.legs[i]
        j = round((len(frames) - 1) * u)
        row = frames[j]
        sample = self.samples[i].get(row["id"])
        recorded = folder / f"{row['index']:05d}.hevc"
        spin = min(len(self.spin) - 1, max(0, int((t - 2) * len(self.spin) / 7)))
        camera = still(self.spin[spin] if t < 10 else recorded)
        route = self.map(spin).copy()
        d = ImageDraw.Draw(route)
        if t >= 10:
            path = [
                (
                    492 + 66 * (f["body"]["position"][0] - self.origin[0]),
                    164 + 66 * (f["body"]["position"][2] - self.origin[2]),
                )
                for f in frames[: j + 1]
                if "id" in f
            ]
            x, y = path[-1]
            if len(path) > 1:
                d.line(path, INK, 4)
            look = Rotation.from_quat(row["camera"]["rotation"]).apply([0, 0, -1])
            angle = math.degrees(math.atan2(look[2], look[0]))
            ImageDraw.Draw(route, "RGBA").pieslice(
                (x - 87, y - 87, x + 87, y + 87),
                angle - 42,
                angle + 42,
                (63, 208, 201, 85),
            )
            d.ellipse((x - 9, y - 9, x + 9, y + 9), LIVE, INK, 3)
            d.text(
                (954, 266),
                f"{row['time']:04.1f} s",
                font=font(22),
                fill=INK,
                anchor="rm",
            )
        phone_time = 0
        web = "spin"
        if t >= 12:
            phone_time = self.samples[i].get(row["id"], {}).get("time")
            if phone_time is None:
                phone_time = next(
                    (
                        self.samples[i][f["id"]]["time"]
                        for f in frames[j::-1]
                        if f["id"] in self.samples[i]
                    ),
                    0,
                )
            web = max(
                (
                    k
                    for k, v in self.times.items()
                    if k != "finished" and v <= phone_time
                ),
                key=self.times.get,
                default="spin",
            )
        name = next(
            (s["key"] for s in reversed(self.screens[i]) if s["time"] <= phone_time),
            self.screens[i][0]["key"],
        )
        if t < 2.5:
            name = "typed"
        elif t < 5:
            name = "confirmed"
        elif t < 9:
            name = "scanning"
        elif t < 10:
            name = "confirm"
        elif 32 <= t < 36:
            name = "battery"
        elif t >= 61:
            name = "done"
            web = "finished"
        elif t >= 57:
            name = "copy"
        elif self.questions[i] and (
            sample
            and sample.get("question")
            or abs(
                j
                - next(
                    n
                    for n, f in enumerate(frames)
                    if f["id"] == self.questions[i]["id"]
                )
            )
            <= 10
        ):
            name = f"{i}-question"
            if i and "question" in self.times:
                web = "question"
        overlay = still(self.root / "phone" / (name + ".png")).convert("RGBA")
        phone = Image.new("RGB", overlay.size, "#191b1b")
        backdrop = ImageOps.fit(camera, overlay.size)
        phone.paste(Image.blend(phone, backdrop, 0.56))
        if name == "confirmed":
            phone.paste(self.outline())
        phone.paste(overlay, mask=overlay.getchannel("A"))
        feed, area, photo = self.slots(name)
        if feed:
            panel(phone, camera, *feed, r=16)
        if area and photo:
            target = self.questions[i]["question"]["target"]["area"]["outline"]
            local = route.copy()
            xy = [
                (492 + 66 * (p[0] - self.origin[0]), 164 + 66 * (p[1] - self.origin[2]))
                for p in target
            ]
            ImageDraw.Draw(local, "RGBA").polygon(
                xy, fill=(63, 208, 201, 110), outline=INK, width=3
            )
            panel(phone, local.crop((164, 0, 820, 328)), *area, r=12)
            panel(phone, camera, *photo, r=12)
        panel(output, phone, 60, 128, 408, 884, 46)
        panel(output, still(self.root / "web" / (web + ".jpg")), 496, 128, 1364, 618)
        panel(output, camera, 496, 766, 438, 246)
        panel(output, route, 954, 766, 906, 246)
        draw.text((496, 49), "Neo 2", font=font(26), fill=MUTE)
        draw.text((1576, 49), f"0{i + 1}  /  02", font=font(23), anchor="ra", fill=MUTE)
        draw.line((60, 1045, 1860, 1045), "#2d3030", 3)
        draw.line((60, 1045, 60 + 1800 * t / 66, 1045), LIVE, 3)
        return output


def render(root, preview):
    edit = Edit(root)
    for t in (2, 4, 15, 19, 28, 42, 45, 54, 64):
        edit.frame(t).save(root / f"frame-{t}.jpg", quality=94)
    if preview:
        return
    with av.open(
        str(root.with_suffix(".mp4")), "w", options={"movflags": "+faststart"}
    ) as out:
        stream = out.add_stream("libx264", rate=15)
        stream.width, stream.height = 1920, 1080
        stream.pix_fmt = "yuv420p"
        stream.codec_context.thread_count = 2
        stream.options = {"preset": "veryfast", "crf": "17"}
        for n in range(66 * 15):
            frame = av.VideoFrame.from_image(edit.frame(n / 15))
            frame.pts = n
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)


if __name__ == "__main__":
    render(Path(sys.argv[1]), "--preview" in sys.argv)
