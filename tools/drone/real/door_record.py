"""Build and capture the frozen doorway scenes. The recorder never rates clearance."""

import ctypes as ct
import io
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import imageio_ffmpeg
import numpy as np
from scipy.spatial.transform import Rotation

import compose
import personal
import tum

FITTED = "3219be34f"
TRACK = "f1ab79924"
DEPTH = "281d25f6a"
TIMES = 4 + np.arange(60) / 10
LENS = np.array([0.55, 264 / 270, 0.5, 0.5])
CENTER = np.array([0.08, 0.0, -0.08])
HAZARDS = (
    "h8",
    "v8",
    "s8",
    "h3",
    "v3",
    "s3",
    "glass",
    "edge",
    "black",
    "behind",
    "box",
    "chair",
    "curtain",
    "person",
)
SEEDS = (53, 79, 113)
OBLIQUE = 127


def objects(kind):
    # Local axis-aligned solids plus display level. The edge-on leaf's
    # narrow leading edge alone is opaque. Transparent panels return the wall.
    if kind in ("glass", "behind", "black", "curtain"):
        return [
            [-0.4, 0, -0.01, 0.4, 2, 0.01, {"black": 0, "curtain": 78}.get(kind, -1)]
        ]
    if kind == "edge":
        return [
            [-0.006, 0, 0, 0.006, 2, 0.80, -1],
            [-0.012, 0, -0.01, 0.012, 2, 0.01, 90],
        ]
    if kind == "box":
        return [[-0.32, 0, -0.17, 0.24, 1.02, 0.23, 72]]
    if kind == "person":
        return [
            [-0.12, 1.49, -0.12, 0.12, 1.76, 0.11, 151],
            [-0.24, 0.71, -0.13, 0.24, 1.49, 0.14, 57],
            *[[x, 0, -0.10, x + 0.14, 0.71, 0.12, 38] for x in (-0.17, 0.03)],
        ]
    if kind == "chair":
        return [
            [-0.27, 0.43, -0.25, 0.27, 0.51, 0.25, 84],
            [-0.27, 0.51, 0.20, 0.27, 1.04, 0.25, 76],
            *[
                [x, 0, z, x + 0.045, 0.43, z + 0.045, 65]
                for x, z in itertools.product((-0.25, 0.205), (-0.23, 0.185))
            ],
        ]
    return []


def scenes(phase):
    if phase == "angle":
        for width, dark, pattern in itertools.product(
            (70, 80, 90, 100), (0, 1), (0, 1)
        ):
            yield (OBLIQUE, width, 20, dark, pattern, "empty")
        return
    seed = {"choose": 17, "report": 53}[phase]
    for width, yaw, dark, pattern in itertools.product(
        (70, 80, 90, 100), (0, 20), (0, 1), (0, 1)
    ):
        yield (seed, width, yaw, dark, pattern, "empty")
    if phase == "report":
        for seed in SEEDS:
            if seed != 53:
                yield (seed, 80, 0, 0, 1, "empty")
            for kind in HAZARDS:
                yield (seed, 80, 0, 0, 1, kind)


def tag(scene, clean):
    return "_".join(map(str, (*scene, int(clean))))


def path(yaw, scan=False, oblique=False):
    if scan:
        x = np.array([-0.23, 0, 0.23, -0.20, 0, 0.20, 0])
        y = np.array([0.98, 1.08, 1.12, 1.1, 0.91, 0.97, 1])
        z = np.array([1.44, 1.38, 1.55, 1.68, 1.55, 1.4, 1.50])
    else:
        t = TIMES - 4
        x = 0.31 * np.sin(np.pi * t / 3.9)
        y = 1 + 0.08 * np.sin(np.pi * t / 3)
        z = np.full(len(t), 1.60)
    heading = np.arctan2(x, z) * 0.65
    if oblique:
        x = x - 1.6 * np.tan(np.radians(20))
        heading = np.arctan2(x, z)
    base = Rotation.from_euler("y", yaw, degrees=True)
    p = CENTER + base.apply(np.c_[x, y, z])
    q = base * Rotation.from_euler("y", heading[:, None])
    return p, q, np.c_[x, y, -z, np.cos(heading), -np.sin(heading)].astype("f")


def build(root):
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        scratch = Path(tmp)
        for file in ("Sensor.cpp", "include/COptics.h"):
            (scratch / Path(file).name).write_text(
                compose.git("show", FITTED + ":tools/drone/e2e/Sources/COptics/" + file)
            )
        subprocess.run(
            [
                "c++",
                "-O3",
                "-shared",
                "-std=c++17",
                "-fPIC",
                "-I",
                tmp,
                str(HERE / "Door.cpp"),
                str(scratch / "Sensor.cpp"),
                "-o",
                str(root / "camera.so"),
            ],
            check=True,
        )
        compose.CACHE = scratch / "build"
        work = compose.prepare(compose.resolve(TRACK), compose.resolve(DEPTH))
        # Output-only additions to the bench harness. No guard or map input.
        driver = work / "Sources/Replay/Replay.swift"
        src = driver.read_text().replace(
            'print("p", i, pose.positionBound(age: 0),',
            """let v = pose.velocity ?? .zero
        print("p", i, v.x,v.y,v.z,t[2],t[3],t[4],t[5],pose.positionBound(age: 0), pose.turnLimit, pose.velocityError,""",
        )
        src = src.replace(
            "survey.observe(grid)",
            """if let hits = grid.possibleObstacles {
          for (j,z) in hits.enumerated() where z>0 { print("w",i,j,z) }
        }""",
        ).replace("for key in keys { survey.observe(key.depth, spin: true) }", "")
        driver.write_text(src)
        subprocess.run(
            [
                "swift",
                "build",
                "--disable-sandbox",
                "-j",
                "4",
                "-c",
                "release",
                "--product",
                "Replay",
            ],
            cwd=work,
            env={**os.environ, "HOME": str(scratch)},
            check=True,
        )
        shutil.copy(work / ".build/release/Replay", root / "door")


def draw(lib, scene, scan):
    seed, width, yaw, dark, pattern, kind = scene
    if scan:
        kind = "empty"
    boxes = np.array([v for v in objects(kind) if v[-1] >= 0], "f")
    cable = ("hvs".index(kind[0]) + 1) if kind in HAZARDS[:6] else 0
    thickness = int(kind[-1]) / 1000 if cable else 0.0
    w, h = (640, 480) if scan else (480, 270)
    p, q, camera = path(yaw, scan, seed == OBLIQUE)
    frames = np.empty((len(p), h, w), "u1")
    depths = np.empty(frames.shape, "f")
    for cam, im, z in zip(camera, frames, depths, strict=True):
        lib.draw(
            w,
            h,
            seed,
            pattern,
            dark,
            ct.c_float(width * 0.01),
            cam.ctypes,
            boxes.ctypes,
            len(boxes),
            cable,
            ct.c_float(thickness),
            im.ctypes,
            z.ctypes,
        )
    return p, q, frames, depths


def hevc(images):
    ff = imageio_ffmpeg.get_ffmpeg_exe()

    def run(args, data):
        return subprocess.run(
            [
                ff,
                "-loglevel",
                "error",
                "-threads",
                "1",
                "-filter_threads",
                "1",
                *args,
                "pipe:1",
            ],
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
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx265",
            "-preset",
            "ultrafast",
            "-tune",
            "zerolatency",
            "-x265-params",
            "keyint=1:repeat-headers=1:aud=1:pools=none:frame-threads=1:log-level=error:crf=21",
            "-f",
            "hevc",
        ],
        images.tobytes(),
    )
    return np.frombuffer(
        run(
            ["-f", "hevc", "-i", "pipe:0", "-pix_fmt", "gray", "-f", "rawvideo"], stream
        ),
        "u1",
    ).reshape(images.shape)


def record(lib, root, scene):
    scan_p, scan_q, im, z = draw(lib, scene, True)
    rec = personal.Run.__new__(personal.Run)
    rec.keys = {
        False: [
            personal.key(1 + i * 0.3, scan_p[i], scan_q[i], im[i], z[i])
            for i in range(len(im))
        ]
    }
    rec.phone = np.array([0.55, 352 / 480, 0.5, 0.5])
    rec.flight = LENS
    p, q, raw, z = draw(lib, scene, False)
    rec.times = TIMES
    rec.sample = np.arange(len(p))
    t = np.r_[3.9, TIMES, 10.0]
    rec.helpers, _ = personal.packet(
        t,
        np.vstack((p[0], p, p[-1])),
        Rotation.from_quat(q.as_quat()[np.r_[0, rec.sample, -1]]),
        np.ones(len(t), bool),
        TIMES + tum.LAG,
        scan_p[-1, 1],
    )
    mat = (q * tum.FLIP).as_matrix()
    old = np.maximum(0, rec.sample - 1)
    change = np.concatenate((mat, (p - p[old])[:, :, None]), axis=2)
    motion = (mat[old].transpose(0, 2, 1) @ change).astype("f")
    exposed = np.empty_like(raw)
    lib.expose(scene[0], len(p), motion.ctypes, z.ctypes, raw.ctypes, exposed.ctypes)
    for clean in (
        [False, True]
        if scene[-1] == "empty" and scene[0] in (17, 53, OBLIQUE)
        else [False]
    ):
        rec.feed = raw if clean else hevc(exposed)
        wire = io.BytesIO()
        rec.send(wire, True, False, "helpers")
        result = subprocess.run(
            [root / "door"],
            input=wire.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        pose = np.full((60, 17), np.nan)
        grid = np.zeros((60, 3, 2304), "f")
        end = False
        refused = False
        for line in result.stdout.splitlines():
            typ, *vals = line.split()
            if typ == b"refused":
                refused = True
                continue
            i = int(vals[0])
            if typ == b"p":
                pose[i] = [float(s) for s in vals[1:]]
            elif typ == b"d":
                if abs(float(vals[2]) - TIMES[i] - tum.LAG) > 1e-6:
                    raise ValueError("stale depth")
                grid[i, :2, int(vals[1])] = [float(a) for a in vals[3:5]]
            elif typ == b"w":
                grid[i, 2, int(vals[1])] = float(vals[2])
            elif typ == b"end" and i == 60:
                end = True
            else:
                raise ValueError("invalid replay output")
        assert end
        np.savez_compressed(
            root / (tag(scene, clean) + ".npz"), pose=pose, grid=grid, refused=refused
        )
        print(
            tag(scene, clean),
            np.isfinite(pose[:, 0]).sum(),
            (grid[:, 0] > 0).sum(),
            flush=True,
        )


def capture_phase(root, lib, phase):
    for scene in scenes(phase):
        if scene[-1] in ("glass", "behind"):
            # The injected background return has the identical observation stream.
            shutil.copy(
                root / (tag((*scene[:-1], "empty"), False) + ".npz"),
                root / (tag(scene, False) + ".npz"),
            )
        else:
            record(lib, root, scene)

    subprocess.run(
        [sys.executable, "-IB", HERE / "door_score.py", root, phase], check=True
    )


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    if sys.argv[2] == "choose":
        build(root)
        phases = ("choose", "report")
    elif sys.argv[2] in ("report", "angle") and (root / "selection.json").exists():
        phases = (sys.argv[2],)
    else:
        raise SystemExit("choose first")
    lib = ct.CDLL(str(root / "camera.so"))
    lib.draw.restype = lib.expose.restype = None
    for phase in phases:
        print(phase, flush=True)
        capture_phase(root, lib, phase)
