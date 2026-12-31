"""Overhead plan and camera replay from ScanSim's recorded exposures."""

import argparse
import json
import math
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageStat

INK = "#f5f4f0"
MUTE = "#a7aca8"
TEAL = "#3fd0c9"
W, H = 1280, 720
TITLES = [
    "Studio", "Hall", "Apartment", "Closed door", "Glass room", "Gallery",
    "Split level", "Garden", "Factory", "Ranch", "Barn", "Courtyard",
]


@lru_cache
def font(size, name="Ubuntu-M"):
    return ImageFont.truetype(f"/usr/share/fonts/truetype/ubuntu/{name}.ttf", size)


class Replay:
    def __init__(self, scene, index):
        self.poses = scene["cameras"]
        self.score = scene["coverage"]
        self.tracker = scene.get("tracker", "stand-in")
        self.period = scene.get("period", 0.7)
        boxes = scene["boxes"]
        (left, _, top), (right, _, bottom) = boxes[0]
        self.scale = min(590 / (right - left), 536 / (bottom - top))
        self.cx = 351 - self.scale * (left + right) / 2
        self.cy = 356 - self.scale * (top + bottom) / 2
        self.path = [self.project(p["position"]) for p in self.poses]
        base = Image.new("RGB", (W, H), "#0e0f0f")
        pen = ImageDraw.Draw(base)
        pen.rounded_rectangle((24, 24, 678, 696), 26, fill="#161a1a")
        for y in range(48, H-40, 18):
            for x in range(48, 665, 18):
                pen.point((x, y), "#454f4b")
        pen.rectangle([self.project(p) for p in boxes[0]], fill="#242e30")
        if index in (7, 9, 10, 11):
            pen.rectangle([self.project(p) for p in boxes[0]], fill="#29372e")
        if index == 9:
            for x in range(-40, 44, 10):
                pen.line([self.project((x, 0, top)), self.project((x, 0, bottom))], "#394734")
        if index == 8:
            for z in [-18, -5, 5, 18]:
                for x in range(-53, 53, 3):
                    pen.line([self.project((x, 0, z)), self.project((x+2, 0, z))], "#967d43")
        for a, b in sorted(boxes[1:], key=lambda box: box[1][1]):
            if index == 9 and b[1] - a[1] < 0.01:
                pen.line([self.project(a), self.project(b)], "#ffb562", width=2)
                continue
            if index == 9:
                # Classify by footprint and thickness. A tree's crown
                # height varies with grade, as do the two barn roofs.
                dx, dy, dz = (hi-lo for lo, hi in zip(a, b))
                (x, y), (u, v) = self.project(a), self.project(b)
                if 2 < dx < 5 and 2 < dz < 5 and dy > 2:
                    pen.ellipse((x+2, y+3, u+2, v+3), "#14241d")
                    pen.ellipse((x, y, u, v), "#486a4f", "#80a076")
                    pen.ellipse((x+3, y+2, u-5, v-6), "#5a825a")
                    continue
                if dx > 8 and dz > 8 and dy <= 0.55:
                    if dy < 0.3:
                        roof, ridge = ("#904e3b", "#d38459") if x < self.cx else ("#38676b", "#70a49b")
                    else:
                        roof, ridge = "#9a9686", "#e1d9ba"
                    pen.rectangle((x+3, y+4, u+3, v+4), "#101b16")
                    pen.rectangle((x, y, u, v), roof, ridge)
                    pen.line(((x+u)/2, y, (x+u)/2, v), ridge, 2)
                    for j in range(int(y)+6, int(v)-2, 6):
                        pen.line((x+2, j, u-2, j), ridge)
                    continue
            if a[1] > 2.25 or (b[1] - a[1] < 0.06 and a[1] > 1.85):
                continue
            wall = b[1] - a[1] > 1.6
            color = "#b9b7aa" if wall else "#545c59"
            edge = "#e4decc" if wall else "#818984"
            if index == 8 and b[0] - a[0] > 2:
                color, edge = ("#934f38", "#c67759") if a[2] > 0 else ("#396668", "#729993")
            lo, hi = self.project(a), self.project(b)
            pen.rectangle([(lo[0]+2, lo[1]+3), (hi[0]+2, hi[1]+3)], "#101615")
            pen.rectangle([lo, hi], fill=color, outline=edge)
        step = next(v for v in (0.5, 1, 2, 5, 10, 20) if self.scale*v >= 48)
        length = self.scale * step
        pen.line((58, 657, 58+length, 657), INK, 2)
        for x in (58, 58+length):
            pen.line((x, 653, x, 661), INK, 2)
        pen.text((71+length, 656), f"{step:g} m", font=font(17), fill=MUTE, anchor="lm")
        pen.text((638, 655), f"{right-left:.1f} × {bottom-top:.1f} m",
                 font=font(18, "UbuntuMono-R"), fill=MUTE, anchor="rm")
        pen.rounded_rectangle((733, 76, 857, 113), 19, fill="#25302e")
        pen.text((795, 94), "Simulated", font=font(18), fill=INK, anchor="mm")
        pen.text((730, 163), TITLES[index], font=font(44), fill=INK, anchor="lm")
        pen.line((733, 591, 1213, 591), "#2d3030", 1)
        self.marks = iter(scene.get("marks", []))
        self.mark = next(self.marks, None)
        self.detail = []
        if self.scale < 10:
            # Show sub-metre changes even on the hundred-metre plan.
            left, right = min(x for x, _ in self.path), max(x for x, _ in self.path)
            top, bottom = min(y for _, y in self.path), max(y for _, y in self.path)
            factor = min(6, 174 / max(1, right-left), 58 / max(1, bottom-top))
            if factor > 1:
                self.detail = [(1110 + factor*(x-(left+right)/2), 161 + factor*(y-(top+bottom)/2))
                               for x, y in self.path]
            else:
                # Altitude profile for flights that already fill the plan.
                heights = [p["position"][1] for p in self.poses]
                extent = max(1, max(heights) - min(heights))
                self.detail = [(1021 + 178*i/max(1, len(heights)-1),
                                188 - 54*(height-min(heights))/extent)
                               for i, height in enumerate(heights)]
            pen.rounded_rectangle((1005, 121, 1213, 201), 15, fill="#161a1a")
            for v in range(1018, 1210, 12):
                for u in range(132, 195, 12):
                    pen.point((v, u), "#454f4b")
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
        if self.mark:
            ink = ImageDraw.Draw(self.base, "RGBA")
            while self.mark and self.mark[2] <= 0.25 + i*self.period:
                u, v = self.project((self.mark[0], 0, self.mark[1]))
                r = 0.15 * self.scale
                ink.rectangle((u-r, v-r, u+r, v+r), (69, 175, 162, 48))
                self.mark = next(self.marks, None)
        frame = self.base.copy()
        pen = ImageDraw.Draw(frame, "RGBA")
        x, y = self.path[i]
        a, b, c, d = self.poses[i]["rotation"]
        angle = math.atan2(-2 * (a*c + b*d), 1 - 2*(a*a + b*b))
        if self.detail:
            if i:
                pen.line(self.detail[:i+1], fill=TEAL, width=2, joint="curve")
            self.ring(pen, self.detail[0], 4, "#121616", INK)
            self.ring(pen, self.detail[i], 4, TEAL, INK)
        radius = min(94, int(max(5, self.poses[i]["position"][1])*self.scale))
        for r in range(radius, 0, -max(1, radius//18)):
            pen.pieslice((x-r, y-r, x+r, y+r), math.degrees(angle)-132,
                         math.degrees(angle)-48, fill=(63, 208, 201, 6))
        small = self.scale < 10
        if i:
            pen.line(self.path[:i+1], fill="#101515", width=4 if small else 6, joint="curve")
            pen.line(self.path[:i+1], fill=TEAL, width=2 if small else 3, joint="curve")
        self.ring(pen, self.path[0], 4 if small else 10, "#121616", INK)
        self.ring(pen, (x, y), 3 if small else 6, TEAL, INK)
        frame.paste(picture, (733, 211), self.mask)
        elapsed = int(0.25 + i * self.period)
        pen.text((1213, 94), f"{elapsed//60:02}:{elapsed%60:02}",
                 font=font(25, "UbuntuMono-R"), fill=MUTE, anchor="rm")
        pen.text((731, 539), f"{100*self.score[i]:.2f}%", font=font(38), fill=INK, anchor="lm")
        pen.text((733, 577), self.tracker, font=font(16), fill=MUTE, anchor="lm")
        pen.rounded_rectangle((904, 534, 1213, 541), 4, fill="#2d3030")
        pen.rounded_rectangle((904, 534, 904 + 309*self.score[i], 541), 4, fill=TEAL)
        height = self.poses[i]["position"][1] - self.poses[0]["position"][1]
        if abs(height) < 0.005:
            height = 0.0
        pen.text((733, 629), "Height", font=font(19), fill=MUTE, anchor="lm")
        pen.text((1213, 629), f"{height:.2f} m", font=font(24,"UbuntuMono-R"), fill=INK, anchor="rm")
        return frame


def smooth(scene):
    # Interpolate the measured camera transform, then render the geometry
    # afresh at each intermediate pose. Hold the last known coverage score.
    cameras, scores = [], []
    for i, pose in enumerate(scene["cameras"]):
        if i:
            prev = scene["cameras"][i-1]
            a, b = prev["rotation"], pose["rotation"]
            sign = 1 if sum(u*v for u, v in zip(a, b)) >= 0 else -1
            q = [u + sign*v for u, v in zip(a, b)]
            norm = math.sqrt(sum(u*u for u in q))
            p = [(u+v)/2 for u, v in zip(prev["position"], pose["position"])]
            cameras.append(dict(position=p, rotation=[u/norm for u in q]))
            scores.append(scene["coverage"][i-1])
        cameras.append(pose)
        scores.append(scene["coverage"][i])
    return dict(scene, cameras=cameras, coverage=scores, period=0.35)


def render(out, binary, index, video):
    scene = json.loads((out / f"run-{index}.json").read_text())
    if video:
        scene = smooth(scene)
    view = Replay(scene, index)
    indices = range(0, len(view.poses), 1 if video else max(1, len(view.poses)//80))
    with tempfile.TemporaryDirectory(dir=out) as folder:
        Path(folder, f"run-{index}.json").write_text(json.dumps(
            dict(scene, cameras=[view.poses[i] for i in indices])))
        render_frames(out, binary, folder, index, view, indices, video)


def render_frames(out, binary, folder, index, view, indices, video):
    camera = subprocess.Popen([binary, folder, "--replay", str(index)], stdout=subprocess.PIPE)
    if video:
        ffmpeg = shutil.which("ffmpeg") or next((Path.home() / ".cache/ms-playwright").glob("ffmpeg-*/ffmpeg-linux"))
        writer = subprocess.Popen([
            ffmpeg, "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", "24",
            "-vcodec", "mjpeg", "-threads", "1", "-i", "pipe:0", "-an", "-threads", "2",
            "-c:v", "libvpx", "-deadline", "realtime", "-b:v", "3M",
            "-pix_fmt", "yuv420p", out / f"flight-{index}.webm",
        ], stdin=subprocess.PIPE)
    best = -1
    for i in indices:
        pose = view.poses[i]
        rgb = camera.stdout.read(480 * 270 * 3)
        picture = Image.frombytes("RGB", (480, 270), rgb)
        a, b, c, d = pose["rotation"]
        pitch = abs(2 * (a*d - b*c))
        if video:
            frame = view.draw(i, picture)
            frame.save(writer.stdin, "JPEG", quality=95, subsampling=0)
            if i in (len(view.poses)//4, len(view.poses)//2):
                frame.save(out / f"sample-{index}-{i}.png")
        if pitch < 0.5 and pose["position"][1] > 0.8:
            preview = picture.resize((80, 45))
            colour = ImageStat.Stat(preview)
            detail = sum(colour.stddev) - abs(135 - sum(colour.mean)/3) / 2
            if detail > best:
                best, still = detail, picture
    if camera.wait():
        raise RuntimeError("camera replay failed")
    view.draw(len(view.poses)-1, still if best >= 0 else picture).save(out / f"home-{index}.png")
    if video:
        writer.stdin.close()
        if writer.wait():
            raise RuntimeError("video encoding failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--binary", type=Path, default=Path(".swift-scratch/sim/release/ScanSim"))
    parser.add_argument("--video", type=int, action="append")
    parser.add_argument("--only", type=int, action="append")
    options = parser.parse_args()
    for home in sorted(options.only or range(12), key=lambda i: i in (options.video or [8, 9])):
        if (options.out / f"run-{home}.json").exists():
            render(options.out, options.binary, home, home in (options.video or [8, 9]))
