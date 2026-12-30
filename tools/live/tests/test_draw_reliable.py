"""Estimated depth that would smear in another view becomes empty, never guessed."""

import io
from dataclasses import replace
from typing import Literal

import numpy as np

from draw.contract import TARGET, Camera, ContextPhoto, DrawBundle
from draw.reliable import reliable
from draw.worldverse import package

WIDTH, HEIGHT = TARGET
INSTANT = 1_800_000_000_000


def camera(x: float = 0, z: float = 0) -> Camera:
    pose = np.eye(4)
    pose[:3, 3] = x, 0, z
    return Camera(WIDTH, HEIGHT, 800, 800, 640, 360, pose)


def photo(
    depth: np.ndarray,
    at: Camera,
    source: Literal["sensor", "estimated"] = "estimated",
    value: int = 90,
) -> ContextPhoto:
    rgb = np.full((HEIGHT, WIDTH, 3), value, np.uint8)
    return ContextPhoto(rgb, at, depth.astype(np.float32), "live", f"s{value}", INSTANT, 0, source)


def wall(z: float) -> np.ndarray:
    return np.full((HEIGHT, WIDTH), z, np.float32)


def guide(photos: list[ContextPhoto], target: Camera) -> np.ndarray:
    files = package(DrawBundle(target, photos, INSTANT))
    return np.load(io.BytesIO(files["rendering.npy"]))[-1]


def test_blurred_edge_becomes_empty_and_both_surfaces_stay() -> None:
    depth = wall(4)
    depth[:, :600] = 2
    depth[:, 600:616] = np.linspace(2, 4, 16)
    (clean,) = reliable([photo(depth, camera())])
    assert not clean.depth[:, 600:616].any()
    np.testing.assert_array_equal(clean.depth[:, :580], depth[:, :580])
    np.testing.assert_array_equal(clean.depth[:, 636:], depth[:, 636:])


def test_oblique_floor_stays() -> None:
    # A camera 1.5 m above the floor sees 9 m away at 80 degrees from the normal.
    v = np.arange(HEIGHT) + 0.5 - 360
    depth = np.where(v > 800 * 1.5 / 9, 800 * 1.5 / np.maximum(v, 1), 0)
    floor = np.repeat(depth[:, None], WIDTH, 1)
    (clean,) = reliable([photo(floor, camera())])
    below = int(360 + 800 * 1.5 / 9) + 12
    np.testing.assert_array_equal(clean.depth[below:], floor.astype("f")[below:])


def test_other_cameras_outvote_a_floating_surface() -> None:
    floating = photo(wall(2), camera())
    first, second = (photo(wall(4), camera(x), value=n) for x, n in ((0.2, 91), (-0.2, 92)))
    clean = reliable([floating, first, second])
    # Only the part inside another camera's view can be contradicted.
    assert not clean[0].depth[:, 100:-100].any()
    for before, after in zip((first, second), clean[1:], strict=True):
        np.testing.assert_array_equal(after.depth, before.depth)
    # One supporter against one contradiction is a tie, so the surface stays.
    support = photo(wall(2), camera(0.1), value=93)
    kept = reliable([floating, first, support])[0].depth
    assert kept[:, 200:-200].all()


def test_small_disagreement_and_hidden_surface_stay() -> None:
    a, b = photo(wall(3), camera()), photo(wall(3.2), camera(0.1), value=91)
    for before, after in zip((a, b), reliable([a, b]), strict=True):
        np.testing.assert_array_equal(after.depth, before.depth)


def test_sensor_depth_is_never_changed_but_votes() -> None:
    depth = wall(4)
    depth[:, :600] = 2
    sensor = photo(depth, camera(), "sensor", 91)
    estimated = photo(wall(1), camera())
    clean = reliable([estimated, sensor])
    assert clean[1] is sensor
    assert not clean[0].depth.any()


def test_estimated_surface_at_the_viewpoint_is_left_out() -> None:
    # The wall lands 0.2 m in front of the target, within its 10 percent error at 4 m.
    near = photo(wall(4), camera())
    target = camera(z=3.8)
    assert not guide([near], target)[..., 4].any()
    assert guide([replace(near, depth_source="sensor")], target)[..., 4].all()
    assert guide([near], camera(z=3))[..., 4].all()


def test_only_the_guide_changes() -> None:
    depth = wall(4)
    depth[:, 300:600] = 2
    p = photo(depth, camera())
    p.rgb[:, 300:600] = 200
    bundle = DrawBundle(camera(0.3), [p], INSTANT)
    soft = package(bundle)
    sharp = package(replace(bundle, photos=[replace(p, depth_source="sensor")]))
    assert {k for k in soft if soft[k] != sharp[k]} == {"rendering.npy"}
    np.testing.assert_array_equal(p.depth, depth)
