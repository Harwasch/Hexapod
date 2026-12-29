"""Simulated camera and chair proof. python -m sim.draw OUTPUT_DIRECTORY."""

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from draw.build import build
from draw.contract import TARGET, Camera, DrawBundle, render
from draw.frames import CONTEXT, Capture, Frame, Ring, Row, collect
from draw.worker import Simulated
from register.mesh import Mesh, axes
from sim.room import BASE, look, world
from sim.tapo import K, baseline

INSTANT = 1_700_000_000_000
MOVE = [0.4, 0, -0.5]
HELD = "withheld"
NOISE = 0.005  # metres, uniform bounded simulator noise


def camera(x: float) -> Camera:
    return Camera.from_pose7(
        look((x, 2.35, 2.55), (0.8, 0.8, 0)),
        width=640,
        height=360,
        fx=float(K[0, 0]),
        fy=float(K[1, 1]),
        cx=320,
        cy=180,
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


def proof(bundle: DrawBundle, truth: dict[str, tuple[Mesh, Camera]], folder: Path) -> Row:
    report: Row = {}
    images = []
    chair = np.array(next(b.center for b in BASE if b.name == "chair"))
    chair[1] += next(b.size[1] for b in BASE if b.name == "chair") / 2
    for source in ("live", "scan"):
        pixels, depths, observations = [], [], []
        for p in bundle.photos:
            if p.source != source:
                continue
            mesh, c = truth[p.sensor_id]
            # Independent simulator convention (integer-centred K and original pose).
            pose = np.array(c.to_pose7())
            expected, z = mesh.render(pose, K, CONTEXT)
            np.testing.assert_array_equal(p.rgb, expected)
            y, x = np.nonzero(z)
            y, x = y[::31], x[::31]
            rays = np.column_stack((x, y, np.ones(len(x)))) @ np.linalg.inv(K).T
            xyz = (rays * z[y, x, None]) @ axes(pose).T + pose[:3]
            uvz = p.camera.project(xyz)
            pixels.append(np.linalg.norm(uvz[:, :2] - np.column_stack((x + 0.5, y + 0.5)), axis=1))
            rerender = render(mesh, p.camera)
            depths.append(abs(p.depth - rerender.depth).ravel())
            # Half a pixel is the rounding boundary. Allow one float32 ulp on the
            # sum of true depth and the specified bounded noise.
            assert pixels[-1].max() < 0.5
            assert depths[-1].max() <= NOISE + np.spacing(z.max())
            point = chair + MOVE if source == "live" else chair
            u, v, d = c.project(point)
            if 0 <= u < c.width and 0 <= v < c.height:
                i, j = int(v), int(u)
                # A centre ray and the closest sample on the horizontal chair seat.
                # Compare within a pixel footprint at the seat's angle of incidence.
                footprint = d / c.fy * np.linalg.norm(point - pose[:3]) / abs(point[1] - pose[1])
                if abs(z[i, j] - d) <= footprint:
                    assert np.array_equal(p.rgb[i, j], expected[i, j])
                    observations.append([j, i])
            images.append((source, Image.fromarray(p.rgb)))
        if pixels:
            assert observations, "chair seat outside every camera"
        report[source] = {
            "photos": len(pixels),
            "pixel_error": stats(pixels),
            "depth_error_m": stats(depths),
            "chair_pixels": observations,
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
    truth: dict[str, tuple[Mesh, Camera]] = {}
    ring = Ring()
    roster: list[Row] = []
    scans = []
    for i, x in enumerate((-2.1, -0.4, 1.2, 2.5)):
        c = camera(x)
        scan = render(before, c)
        sid = f"scan-{i}"
        scans.append(Frame(sid, INSTANT - 60000 + i, scan.rgb, c, scan.depth))
        truth[sid] = before, c
    for i in range(count):
        c = camera((i + 0.5) * 5 / count - 2.5)
        sid = f"live-{i}"
        truth[sid] = now, c
        ring.add(sid, capture(c, render(now, c).rgb, INSTANT + i), INSTANT + 20)
        roster.append({"id": sid})
    c = camera(0.2)
    real = render(now, c)
    ring.add(HELD, capture(c, real.rgb, INSTANT, real.depth), INSTANT)
    ring.add("stale", capture(c, real.rgb, INSTANT - 2000), INSTANT)
    ring.add("unplaced", Capture(INSTANT, real.rgb, None), INSTANT)
    roster.extend({"id": sid} for sid in (HELD, "stale", "unplaced"))
    evidence = collect(ring, roster, INSTANT, HELD)
    assert evidence.held and evidence.held.depth is None
    target = evidence.held.pinhole(TARGET)

    async def simulated(rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
        depth = render(now, camera).depth
        noise = rng.uniform(-NOISE, NOISE, depth.shape).astype("f")
        return np.where(depth > 0, depth + noise, depth), 1.0

    fake = Simulated("atlas")
    bundle = await build(
        target, INSTANT, evidence.live, scans, evidence.skipped, before, fake.max_photos, simulated
    )
    assert {s.sensor_id: s.reason for s in bundle.skipped} == {
        "stale": "stale",
        "unplaced": "unplaced",
    }
    assert all(
        p.sensor_id != HELD
        and not np.array_equal(p.rgb, real.rgb)
        and not np.array_equal(p.depth, real.depth)
        for p in bundle.photos
    )
    assert len(bundle.photos) == count + len(scans)
    bundle.save(folder)
    assert HELD not in (folder / "bundle.json").read_text()
    picture = await fake.draw(bundle)
    (folder / "simulated.png").write_bytes(picture.data)
    Image.fromarray(evidence.held.rectify(target)[0]).save(folder / "real.png")
    return {
        "simulated": True,
        "live_depth": "Simulated truth with uniform ±5 mm noise, no GPU",
        "hidden_excluded": True,
        "skipped": [vars(s) for s in bundle.skipped],
        **proof(bundle, truth, folder),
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
