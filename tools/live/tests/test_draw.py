import io
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from draw.contract import (
    TARGET,
    Adapter,
    Camera,
    ContextPhoto,
    DrawBundle,
    DrawError,
    Model,
    Picture,
    Render,
    SkippedSensor,
)
from register.mesh import Mesh

K = {"width": 1280, "height": 720, "fx": 800, "fy": 750, "cx": 640, "cy": 360}
POSE = [2, -1, 8, 0, 0, 0, 1]
TARGET_CAMERA = Camera.from_pose7(POSE, **K)
SMALL = Camera(4, 3, 3, 4, 2, 1.5, np.eye(4))
PHOTO = ContextPhoto(
    np.zeros((720, 1280, 3), np.uint8),
    replace(TARGET_CAMERA, fy=800),
    np.ones((720, 1280), np.float32),
    "live",
    "a",
    120,
    -3,
    "sensor",
    1.03,
    0.98,
)


def test_pixel_axes_and_pose7() -> None:
    c = TARGET_CAMERA
    np.testing.assert_array_equal(c.project(np.array([2, -1, 6])), [640, 360, 2])
    np.testing.assert_array_equal(c.unproject(np.array([1040, 735, 2])), [3, -2, 6])
    assert c.to_atlas("rub") == (POSE[:3], POSE[3:])
    assert c.to_atlas("rdf") == (POSE[:3], [1, 0, 0, 0])
    pose = [1.0, 2.0, 3.0, 0.5, -0.5, 0.5, 0.5]
    c = Camera.from_pose7(pose, **K)
    np.testing.assert_allclose(c.to_pose7(), pose)
    uvz = np.array([[0.5, 0.5, 2], [1279.5, 719.5, 7], [640, 360, 1]])
    np.testing.assert_allclose(c.project(c.unproject(uvz)), uvz)
    for axes in ("rub", "rdf"):
        xyz, q = c.to_atlas(axes)
        back = Camera.from_atlas(xyz, q, axes, **K)  # type: ignore[arg-type]
        np.testing.assert_allclose(back.c2w, c.c2w)
    with pytest.raises(ValueError):
        c.unproject(np.array([0, 0, 0]))
    with pytest.raises(ValueError):
        TARGET_CAMERA.project(np.array([2, -1, 9]))


def test_validation() -> None:
    for invalid in (
        {"fx": 0},
        {"cy": float("nan")},
        {"c2w": np.diag([-1, 1, 1, 1])},
        {"c2w": np.ones((3, 4))},
        {"c2w": np.diag([1, 2, 1, 1])},
    ):
        with pytest.raises(ValueError):
            replace(SMALL, **invalid)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Camera.from_pose7([0] * 7, **K)
    for bad in (
        replace(PHOTO, exposure_gain=0),
        replace(PHOTO, depth_scale=np.inf),
        replace(PHOTO, offset_ms=0),
        replace(PHOTO, rgb=PHOTO.depth),
        replace(PHOTO, depth=-PHOTO.depth),
        replace(PHOTO, depth=PHOTO.depth.astype(float)),
        replace(PHOTO, depth=PHOTO.depth * np.nan),
        replace(PHOTO, camera=TARGET_CAMERA),
        replace(PHOTO, camera=SMALL),
    ):
        with pytest.raises(ValueError):
            DrawBundle(TARGET_CAMERA, [PHOTO, bad], 123)
    with pytest.raises(ValueError):
        DrawBundle(SMALL, [PHOTO], 123)
    with pytest.raises(ValueError):
        DrawBundle(TARGET_CAMERA, [], 123)
    with pytest.raises(ValueError):
        DrawBundle(TARGET_CAMERA, [PHOTO], 123, [SkippedSensor("a", "hidden")])
    with pytest.raises(ValueError):
        Render(PHOTO.rgb, PHOTO.depth, PHOTO.depth * 2).validate(SMALL)


def test_replay(tmp_path: Path) -> None:
    mesh = Mesh(np.array([[[-1.0, -1, 2], [1, -1, 2], [0, 1, 2]]]), np.zeros((1, 3, 2)), PHOTO.rgb)
    scan = replace(
        PHOTO,
        source="scan",
        sensor_id="b",
        captured_at=10,
        offset_ms=-113,
        depth_source="model3d",
        rgb=np.full_like(PHOTO.rgb, 173),
    )
    bundle = DrawBundle(TARGET_CAMERA, [scan, PHOTO], 123, [SkippedSensor("c", "stale")], mesh=mesh)
    guide = bundle.render(TARGET_CAMERA)
    replace(bundle, guide=guide).save(tmp_path)
    replay = DrawBundle.load(tmp_path)
    assert replay.skipped == bundle.skipped and replay.instant == 123
    assert replay.guide is not None
    np.testing.assert_array_equal(replay.target.c2w, bundle.target.c2w)
    for name in ("depth", "rgb", "opacity"):
        np.testing.assert_array_equal(getattr(replay.guide, name), getattr(guide, name))
    for a, b in zip(replay.photos, bundle.photos, strict=True):
        assert (
            a.sensor_id,
            a.offset_ms,
            a.captured_at,
            a.source,
            a.depth_source,
            a.depth_scale,
            a.exposure_gain,
        ) == (
            b.sensor_id,
            b.offset_ms,
            b.captured_at,
            b.source,
            b.depth_source,
            b.depth_scale,
            b.exposure_gain,
        )
        np.testing.assert_array_equal(a.camera.c2w, b.camera.c2w)
        np.testing.assert_array_equal(a.rgb, b.rgb)
        np.testing.assert_array_equal(a.depth, b.depth)
    rendered = replay.render(SMALL)
    assert rendered.depth[1, 1] == 2 and rendered.opacity[1, 1] == 1
    np.testing.assert_array_equal(rendered.depth, bundle.render(SMALL).depth)


def test_replay_revalidates_private_metadata(tmp_path: Path) -> None:
    bundle = DrawBundle(TARGET_CAMERA, [PHOTO], 123)
    with pytest.raises(DrawError, match="no_guide"):
        bundle.render(SMALL)
    bundle.save(tmp_path)
    manifest = tmp_path / "bundle.json"
    data = json.loads(manifest.read_text())
    assert data.pop("simulated") is False
    manifest.write_text(json.dumps(data))
    assert DrawBundle.load(tmp_path).simulated is False
    manifest.write_text(json.dumps({**data, "simulated": "true"}))
    with pytest.raises(ValueError, match="simulated"):
        DrawBundle.load(tmp_path)
    data["photos"][0]["offset_ms"] += 1
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="capture time"):
        DrawBundle.load(tmp_path)


class Fake:
    name: Model = "atlas"
    max_photos = 1

    def estimate_usd(self, bundle: DrawBundle) -> float:
        return len(bundle.photos) * 0.01

    async def draw(self, bundle: DrawBundle) -> Picture:
        if len(bundle.photos) > self.max_photos:
            raise DrawError("over_limit", billed=False)
        out = io.BytesIO()
        Image.new("RGB", TARGET).save(out, "PNG")
        return Picture(out.getvalue(), *TARGET, 0.4, self.estimate_usd(bundle), "test")


async def test_adapter(tmp_path: Path) -> None:
    adapter: Adapter = Fake()
    DrawBundle(TARGET_CAMERA, [PHOTO], 123).save(tmp_path)
    b = DrawBundle.load(tmp_path)
    pic = await adapter.draw(b)
    assert pic.cost_usd == adapter.estimate_usd(b)
    with pytest.raises(DrawError) as error:
        await adapter.draw(replace(b, photos=[PHOTO, replace(PHOTO, sensor_id="b")]))
    assert error.value.code == "over_limit" and not error.value.billed


def test_skipped_live_sensor_can_have_scan_history_except_hidden() -> None:
    scan = replace(PHOTO, source="scan")
    stale = [SkippedSensor("a", "stale")]
    DrawBundle(TARGET_CAMERA, [scan], 123, stale)
    with pytest.raises(ValueError):
        DrawBundle(TARGET_CAMERA, [PHOTO], 123, stale)
    with pytest.raises(ValueError):
        DrawBundle(TARGET_CAMERA, [scan], 123, [SkippedSensor("a", "hidden")])
