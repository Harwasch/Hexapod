"""Render the recorded poses, with the flight trace and independent surface score."""

import argparse
import json
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

INK = "#f5f4f0"
MUTE = "#a7aca8"
TEAL = "#3fd0c9"
W, H = 1280, 720


def font(size, name="Ubuntu-M"):
    return ImageFont.truetype(f"/usr/share/fonts/truetype/ubuntu/{name}.ttf", size)


class Replay:
    def __init__(self, scene):
        self.poses = scene["cameras"]
        self.score = scene["coverage"]
        boxes = scene["boxes"]
        (left, _, top), (right, _, bottom) = boxes[0]
        self.scale = min(560 / (right - left), 570 / (bottom - top))
        self.cx = 356 - self.scale * (left + right) / 2
        self.cy = 361 - self.scale * (top + bottom) / 2
        self.path = [self.project(p["position"]) for p in self.poses]
        base = Image.new("RGB", (W, H), "#0e0f0f")
        pen = ImageDraw.Draw(base)
        for y in range(12, H, 24):
            for x in range(12, 705, 24):
                pen.point((x, y), "#474c4a")
        for a, b in sorted(boxes, key=lambda box: box[1][1]):
            if a[1] > 2.25 or (b[1] - a[1] < 0.06 and a[1] > 1.85):
                continue
            wall = b[1] - a[1] > 1.6
            color = "#abada6" if wall else "#474e4e" if b[1] > 0 else "#212727"
            edge = "#d1cfc4" if wall else "#717875"
            pen.rectangle([self.project(a), self.project(b)], fill=color, outline=edge)
        pen.rounded_rectangle((733, 208, 1213, 478), 18, fill="#181e1e")
        pen.rounded_rectangle((733, 130, 866, 171), 21, fill="#232727")
        pen.text((799, 150), "Simulated", font=font(20), fill=INK, anchor="mm")
        home = self.path[0]
        self.ring(pen, home, 12, "#121616", INK)
        self.ring(pen, home, 5, INK, INK)
        self.base = base
        self.mask = Image.new("L", (480, 270))
        ImageDraw.Draw(self.mask).rounded_rectangle((0, 0, 479, 269), 18, fill=255)

    def project(self, p):
        return (self.cx + self.scale * p[0], self.cy + self.scale * p[2])

    @staticmethod
    def ring(pen, centre, radius, fill, outline):
        x, y = centre
        pen.ellipse((x - radius, y - radius, x + radius, y + radius),
                    fill=fill, outline=outline, width=2)

    def draw(self, i, picture):
        frame = self.base.copy()
        pen = ImageDraw.Draw(frame, "RGBA")
        x, y = self.path[i]
        a, b, c, d = self.poses[i]["rotation"]
        angle = math.atan2(-2 * (a * c + b * d), 1 - 2 * (a * a + b * b))
        for r in range(100, 0, -5):
            pen.pieslice((x - r, y - r, x + r, y + r),
                         math.degrees(angle) - 132, math.degrees(angle) - 48,
                         fill=(63, 208, 201, 5))
        if i:
            pen.line(self.path[:i+1], fill="#3fd0c9", width=3, joint="curve")
        self.ring(pen, (x, y), 9, TEAL, INK)
        frame.paste(picture, (733, 208), self.mask)
        elapsed = int(0.25 + i * 0.7)
        pen.text((1213, 150), f"{elapsed//60:02}:{elapsed%60:02}",
                 font=font(26, "UbuntuMono-R"), fill=MUTE, anchor="rm")
        pen.text((733, 556), f"{100*self.score[i]:.1f}%", font=font(52),
                 fill=INK, anchor="lm")
        pen.rounded_rectangle((935, 550, 1213, 557), 4, fill="#2d3030")
        pen.rounded_rectangle((935, 550, 935 + 278*self.score[i], 557), 4, fill=TEAL)
        return frame


def render(out, binary, index, video):
    view = Replay(json.loads((out / f"run-{index}.json").read_text()))
    camera = subprocess.Popen([binary, out, "--replay", str(index)], stdout=subprocess.PIPE)
    if video:
        ffmpeg = next((Path.home() / ".cache/ms-playwright").glob("ffmpeg-*/ffmpeg-linux"))
        writer = subprocess.Popen([
            ffmpeg, "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", "24",
            "-vcodec", "mjpeg", "-i", "pipe:0", "-an", "-threads", "2",
            "-c:v", "libvpx", "-deadline", "realtime", "-b:v", "3M",
            "-pix_fmt", "yuv420p", out / f"flight-{index}.webm",
        ], stdin=subprocess.PIPE)
    for i in range(len(view.poses)):
        rgb = camera.stdout.read(480 * 270 * 3)
        if video or i == len(view.poses) - 1:
            frame = view.draw(i, Image.frombytes("RGB", (480, 270), rgb))
            if video:
                frame.save(writer.stdin, "JPEG", quality=92)
    if camera.wait():
        raise RuntimeError("camera replay failed")
    frame.save(out / f"home-{index}.png")
    if video:
        writer.stdin.close()
        if writer.wait():
            raise RuntimeError("video encoding failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--binary", type=Path, default=Path(".swift-scratch/sim/release/ScanSim"))
    parser.add_argument("--video", type=int, default=1)
    options = parser.parse_args()
    for home in range(8):
        if (options.out / f"run-{home}.json").exists():
            render(options.out, options.binary, home, home == options.video)
