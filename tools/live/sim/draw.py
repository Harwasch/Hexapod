"""Simulated camera and chair proof. python -m sim.draw OUTPUT_DIRECTORY."""

import argparse
import asyncio
import json
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from draw.build import build, project
from draw.contract import TARGET, Camera, DrawBundle, render
from draw.frames import Capture, Frame, Ring, Row, collect
from draw.worker import Simulated
from register.mesh import Mesh, axes
from sim.room import BASE, FACES, look, world
from sim.tapo import DIST, baseline

INSTANT = 1_700_000_000_000
MOVE = [0.4, 0, -0.5]
HELD = "withheld"
NOISE = 0.005  # metres, uniform bounded simulator noise


def camera(x: float) -> Camera:
    return Camera.from_pose7(
        look((x, 2.35, 2.55), (0.8, 0.8, 0)),
        width=1280,
        height=720,
        fx=800,
        fy=800,
        cx=640,
        cy=360,
    )


def capture(c: Camera, rgb: np.ndarray, stamp: int, depth: np.ndarray | None = None) -> Capture:
    return Capture(
        stamp,
        rgb,
        {
            "version": 1,
            "registration": "registered",
            "pose": c.to_pose7(),
            "intrinsics": [c.fx, c.fy, c.cx - 0.5, c.cy - 0.5],
            "resolution": c.size,
        },
        depth=depth,
    )


def stats(values: list[np.ndarray]) -> Row | None:
    if not values:
        return None
    return dict(
        zip(
            ("median", "p95", "max"),
            np.percentile(np.concatenate(values), [50, 95, 100]).tolist(),
            strict=True,
        )
    )


def intrinsic(c: Camera) -> np.ndarray:
    return np.array([[c.fx, 0, c.cx - 0.5], [0, c.fy, c.cy - 0.5], [0, 0, 1]])


def distorted(mesh: Mesh, c: Camera) -> np.ndarray:
    # Render past the image edges, then sample through the simulated barrel lens.
    wide = replace(
        c, width=c.width * 2, height=c.height * 2, cx=c.cx + c.width / 2, cy=c.cy + c.height / 2
    )
    y, x = np.indices((c.height, c.width), dtype="f")
    uv = cv2.undistortPoints(
        np.stack([x, y], -1).reshape(-1, 1, 2), intrinsic(c), DIST, P=intrinsic(wide)
    )
    return cv2.remap(render(mesh, wide).rgb, uv.reshape(*x.shape, 2), None, cv2.INTER_LINEAR)


def chair_points() -> np.ndarray:
    """Probe every simulated chair face, including the legs and back."""
    u, v = np.mgrid[0.01:1:32j, 0.01:1:32j].reshape(2, -1, 1)
    return np.concatenate(
        [
            a + u * (b - a) + v * (d - a)
            for box in BASE
            if box.name == "chair"
            for a, b, _, d in box.vertices()[FACES]
        ]
    )


def proof(
    bundle: DrawBundle, truth: dict[str, Frame], before: Mesh, now: Mesh, folder: Path
) -> Row:
    report: Row = {}
    images = []
    for source in ("live", "scan"):
        pixels, depths, observations = [], [], []
        chair = chair_points() + (np.array(MOVE) if source == "live" else 0)
        for p in bundle.photos:
            if p.source != source:
                continue
            raw = truth[p.sensor_id]
            c = raw.camera
            mesh = now if source == "live" else before
            z = render(mesh, p.camera).depth
            depths.append(abs(p.depth - z).ravel() * 1000)
            if source == "scan":
                assert depths[-1].max() <= (NOISE + np.spacing(z.max())) * 1000

            # Check the actual pixels hit by visible chair geometry in this window.
            _, uvz = project(p.camera, chair)
            i, j = uvz[:, :2].astype(int).T
            visible = abs(z[j, i] - uvz[:, 2]) <= uvz[:, 2] / p.camera.fx
            samples = np.unique(np.column_stack((i[visible], j[visible])), axis=0)
            observations.append(len(samples))
            y, x = np.nonzero(z)
            xy = np.vstack([samples, np.column_stack((x[::97], y[::97]))])
            x, y = xy.T
            # Independent native projection and inverse via OpenCV (integer centres).
            rays = np.column_stack((x, y, np.ones(len(x)))) @ np.linalg.inv(intrinsic(p.camera)).T
            pose = np.array(c.to_pose7())
            native = rays @ p.camera.c2w[:3, :3].T @ axes(pose)
            dist = np.array([*raw.radial, 0.0, 0.0])
            uv, _ = cv2.projectPoints(native, np.zeros(3), np.zeros(3), intrinsic(c), dist)
            # Quantize interpolation coordinates only after the phone's quarter turn,
            # as float32 spacing changes across a reversed sensor axis.
            coords = uv
            rgb = raw.rgb
            if raw.moving:
                coords = np.stack((uv[..., 1], c.width - 1 - uv[..., 0]), -1)
                rgb = np.rot90(rgb)
            expected = cv2.remap(rgb, coords.astype("f"), None, cv2.INTER_LINEAR)
            np.testing.assert_array_equal(p.rgb[y, x], expected[:, 0])
            back = cv2.undistortPoints(uv, intrinsic(c), dist)[:, 0]
            xyz = (np.column_stack((back, np.ones(len(x)))) * z[y, x, None]) @ axes(pose).T + pose[
                :3
            ]
            error = np.linalg.norm(p.camera.project(xyz)[:, :2] - (xy + 0.5), axis=1)
            assert error.max() < 0.5
            pixels.append(error)
            images.append((source, Image.fromarray(p.rgb)))
        if pixels:
            assert sum(observations) > 0
        report[source] = {
            "photos": len(pixels),
            "reprojection_px": stats(pixels),
            "depth_error_mm": stats(depths),
            "chair_pixels": observations,
            "chair_pixels_exact": True if pixels else None,
        }
    sheet = Image.new("RGB", (960, ((len(images) + 2) // 3) * 206))
    ink = ImageDraw.Draw(sheet)
    for i, (source, img) in enumerate(images):
        left, top = i % 3 * 320, i // 3 * 206
        sheet.paste(img.resize((320, 180)), (left, top))
        ink.text((left + 6, top + 184), f"Simulated · {source}", font_size=15)
    sheet.save(folder / "contact.png")
    return report


async def scenario(count: int, folder: Path) -> Row:
    folder.mkdir(parents=True, exist_ok=True)
    before = baseline()
    before.uv = before.uv.astype(np.float32)
    now = baseline(boxes=world(1, [{"at": 1, "op": "move", "name": "chair", "delta": MOVE}]))
    rng = np.random.default_rng(41)
    truth: dict[str, Frame] = {}
    ring = Ring()
    roster: list[Row] = []
    scans = []
    for i, x in enumerate((-2.1, -0.4, 1.2, 2.5)):
        c = camera(x)
        scan = render(before, c)
        sid = f"scan-{i}"
        scans.append(Frame(sid, INSTANT - 60000 + i, scan.rgb, c, scan.depth))
        truth[sid] = scans[-1]
    for i in range(count):
        c = camera((i + 0.5) * 5 / count - 2.5)
        sid = f"live-{i}"
        if i == 0:
            # Native landscape 4:3 grid, phone held in portrait.
            pose = c.c2w.copy()
            pose[:, 0], pose[:, 1] = -c.c2w[:, 1], c.c2w[:, 0]
            c = Camera(1280, 960, 800, 800, 640, 480, pose)
        raw = capture(c, distorted(now, c) if i == 1 else render(now, c).rgb, INSTANT + i)
        if i == 0:
            raw = replace(raw, moving=True, pose=tuple(c.to_pose7()))
        if i == 1:
            assert raw.calibration
            raw.calibration["distortion"] = DIST.tolist()
        ring.add(sid, raw, INSTANT + 20)
        roster.append({"id": sid})
    c = camera(0.2)
    real = render(now, c)
    ring.add(HELD, capture(c, real.rgb, INSTANT, real.depth), INSTANT)
    ring.add("stale", capture(c, real.rgb, INSTANT - 2000), INSTANT)
    ring.add("unplaced", Capture(INSTANT, real.rgb, None), INSTANT)
    roster.extend({"id": sid} for sid in (HELD, "stale", "unplaced"))
    evidence = collect(ring, roster, INSTANT, HELD)
    assert evidence.held and evidence.held.depth is None
    truth.update({f.sensor: f for f in evidence.live})
    target = evidence.held.windows(single=True)[0]

    estimates: list[np.ndarray] = []

    async def simulated(rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
        depth = render(now, camera).depth
        noise = rng.uniform(-NOISE, NOISE, depth.shape).astype("f")
        noisy = np.where(depth > 0, depth + noise, depth)
        assert abs(noisy - depth).max() <= NOISE + np.spacing(depth.max())
        estimates.append(noisy * 0.55)
        return estimates[-1], 1.0

    fake = Simulated("atlas")
    bundle = await build(
        target,
        INSTANT,
        evidence.live,
        scans,
        evidence.skipped,
        before,
        fake.max_photos,
        simulated,
        classify=lambda _: True,
    )
    live = (p for p in bundle.photos if p.source == "live")
    for photo, estimate in zip(live, estimates, strict=True):
        np.testing.assert_array_equal(photo.depth, estimate * photo.depth_scale)
    skipped = {s.sensor_id: s.reason for s in bundle.skipped}
    assert skipped["stale"] == "stale" and skipped["unplaced"] == "unplaced"
    assert all(p.sensor_id != HELD and p.camera.size == TARGET for p in bundle.photos)
    bundle.save(folder)
    assert HELD not in (folder / "bundle.json").read_text()
    picture = await fake.draw(bundle)
    (folder / "simulated.png").write_bytes(picture.data)
    Image.fromarray(evidence.held.rectify(target)[0]).save(folder / "real.png")
    return {
        "simulated": True,
        "live_depth": "Simulated truth with uniform ±5 mm noise at 0.55× scale, no GPU",
        "hidden_excluded": True,
        "skipped": [vars(s) for s in bundle.skipped],
        **proof(bundle, truth, before, now, folder),
    }


async def main(folder: Path) -> None:
    reports = {str(n): await scenario(n, folder / str(n)) for n in (0, 1, 3, 8)}
    text = json.dumps(reports, indent=2, allow_nan=False)
    (folder / "report.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    asyncio.run(main(parser.parse_args().folder))
