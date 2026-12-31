"""Scan choice from known target points in the worker's right/down/forward basis."""

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest

from draw import build, scene
from draw.contract import Camera
from draw.frames import Frame
from register.mesh import Mesh
from sim.draw_bench import place

TARGET = Camera.from_pose7(
    [0, 0, 0, 0, 0, 0, 1], width=1280, height=720, fx=800, fy=800, cx=640, cy=360
)
RGB = np.random.default_rng(8).integers(256, size=(32, 32, 3), dtype=np.uint8)
POINT = np.array([[0.0, 0.0, -2.0]])


def scan(name, x=0.0, z=0.0, camera=TARGET):
    pose = camera.c2w.copy()
    pose[0, 3], pose[2, 3] = x, z
    return Frame(name, 10, RGB, replace(camera, c2w=pose))


def pick(scans, limit=16, points=POINT, mesh=None, live=(), strict=True):
    selected, _ = build.choose(TARGET, list(live), scans, mesh, points, limit, strict_scans=strict)
    return [c.frame.sensor for c in selected]


def test_occluder_blocks_the_best_camera():
    # At z=-1 the straight ray hits the screen and the side ray passes to its right.
    triangles = np.array(
        [[[-1.0, -1, -1], [0.2, -1, -1], [0.2, 1, -1]], [[-5.0, -5, -2], [5, -5, -2], [0, 5, -2]]]
    )
    mesh = Mesh(triangles, np.zeros((2, 3, 2)), RGB)
    assert pick([scan("straight"), scan("side", x=1)], mesh=mesh) == ["side"]


@pytest.mark.parametrize("other", [scan("far", z=4), scan("side", x=1)])
def test_detail_and_angle_break_equal_coverage(other):
    assert pick([other, scan("best")], 1) == ["best"]


def test_novel_angle_beats_near_duplicate_and_most_useful_is_last():
    pool = [scan("near", x=0.01), scan("angle", x=0.6), scan("best")]
    for _ in range(2):
        assert pick(pool, 2) == ["angle", "best"]


def test_gain_cutoff_relative_to_first_even_after_a_smaller_second_gain():
    # A .1 degree separation gives the third view < .5% of the first gain.
    scans = [scan("best"), scan("second", x=0.4), scan("tiny", x=0.403)]
    assert pick(scans) == ["second", "best"]
    assert pick([scan("best"), scan("tiny", x=0.005)]) == ["best"]
    assert pick([scan("best"), scan("useful", x=0.01)]) == ["useful", "best"]


def test_blur_loses_a_tie_but_can_still_win():
    blur = replace(scan("z"), rgb=RGB * 0)
    assert pick([blur, scan("a")], 1) == ["a"]
    assert pick([blur]) == ["z"]


def test_portrait_offers_both_ends_and_centre():
    tall = replace(TARGET, width=720, height=1280, cx=360, cy=640)
    photo = scan("portrait", camera=tall)
    assert len(photo.windows()) == 5
    points = np.array([[0.0, y, -2] for y in (-1.4, 0, 1.4)])
    assert pick([photo], points=points) == ["portrait"] * 3


def test_strict_gaps_over_four_live_last_limits_and_live_depth_independence():
    points = np.array([[x, 0.0, -2] for x in np.linspace(-1, 1, 17)])
    lens = replace(TARGET, fx=16000, fy=16000)
    pool = [scan(str(i), x=x, camera=lens) for i, (x, _, _) in enumerate(points)]
    live = [replace(scan(f"live{i}", x=-1, camera=lens), moving=True) for i in range(10)]
    expected = pick(pool, 48, points, live=live)
    assert len(expected) == 16
    assert len(set(expected[:8])) == 8 and "0" not in expected[:8]
    assert all(s.startswith("live") for s in expected[8:])
    assert (
        pick(pool, 48, points, live=[replace(f, depth=np.ones((3, 4))) for f in live]) == expected
    )
    assert len(pick(pool, 6, points, live=live)) == 6
    assert len(pick(pool, 48, points)) == 16
    split = pick(pool, 7, points, live=live, strict=False)
    assert [s.startswith("live") for s in split] == [False] * 3 + [True] * 4


def test_all_revisions_enter_the_pool():
    rows = [
        dict(id=str(i), layer="photo", **{"class": "keyframe"}, version=i, evidenceRefs=["scan"])
        for i in range(150)
    ]
    assert scene.scene_rows(rows[::-1], None)[0] == rows


async def test_table_reused_across_targets_and_invalidated_by_photo_or_mesh():
    rows, data = place(2, 1, 500)
    cache = scene.SceneCache()
    read = AsyncMock(side_effect=data.__getitem__)
    small = AsyncMock(side_effect=data.__getitem__)

    async def draw():
        scans, mesh, sources = await scene.read_scene(rows, read, None, cache=cache, small=small)
        sources.add("held")
        return scans, mesh

    with patch.object(Mesh, "depth", autospec=True, side_effect=Mesh.depth) as render:
        scans, mesh = await draw()
        assert render.call_count == 2
        rows.reverse()
        again, _ = await draw()
        for i, frames in enumerate((scans, again)):
            pick(frames, mesh=mesh, points=POINT + [1, 1, 4 + i])
        assert render.call_count == 2 and small.await_count == 2 and read.await_count == 1
        for i in (0, 2):
            data[10 + i] = data[rows[i]["version"]]
            rows[i]["version"] = 10 + i
            before = render.call_count
            await draw()
            assert render.call_count > before
            # Replacing one of two photos reads just that photo. Replacing
            # the mesh rebuilds visibility with both existing previews.
            assert small.await_count == 3
        _, _, sources = await scene.read_scene(rows, read, None, cache=cache, small=small)
        assert "held" not in sources
        tiny = scene.SceneCache(budget=1)
        await scene.read_scene(rows, read, None, cache=tiny, small=small)
        assert tiny.value is None


async def test_multiple_crops_fetch_and_decode_one_original():
    import io
    import struct

    from PIL import Image

    def data(size, value):
        out = io.BytesIO()
        Image.new("RGB", size, color=(value,) * 3).save(out, "JPEG")
        return (
            struct.pack("<4sHH4f", b"T2KF", 8, 10, 1.0, 0.75, 0.5, 0.5)
            + np.full((10, 8), 2000, "<u2").tobytes()
            + out.getvalue()
        )

    rows = [
        dict(
            id=str(i),
            layer="photo",
            **{"class": "keyframe"},
            version=i,
            deviceMs=i + 1,
            pose=TARGET.to_pose7(),
            evidenceRefs=[name],
        )
        for i, name in enumerate(["winner", "duplicate", "hidden"])
    ]
    small = AsyncMock(return_value=data((240, 320), 10))
    read = AsyncMock(return_value=data((1536, 2048), 180))
    scans, mesh, _ = await scene.read_scene(rows, read, "hidden", small=small)
    assert [c.args[0] for c in small.await_args_list] == [0, 1]
    read.assert_not_awaited()

    async def original(version):
        return scene.original_jpeg(await read(version))

    sizes = []
    convert = Image.Image.convert

    def record(im, *args, **kwargs):
        sizes.append(im.size)
        return convert(im, *args, **kwargs)

    with patch.object(Image.Image, "convert", record):
        result = await build.build(
            TARGET,
            10,
            [],
            scans,
            [],
            mesh,
            16,
            AsyncMock(),
            original=original,
        )
    assert len(result.photos) > 1
    assert all(p.sensor_id == "winner" and p.rgb.min() == 180 for p in result.photos)
    read.assert_awaited_once_with(0)
    assert sizes.count((1536, 2048)) == 1


def test_strict_gap_boundaries_and_new_coverage_after_each_pick():
    # 100 live points of 200 total. Five live points and two new points are allowed.
    points = np.array(
        [[x, 0.0, -2.0] for x in [-1.0] * 94 + [-0.8] + [-0.6] * 5 + [0.0, 0.2] + [1.0] * 98]
    )

    def crop(name, left, right):
        f = 2 * 1280 / (right - left)
        return scan(name, camera=replace(TARGET, fx=f, fy=f, cx=-left * f / 2))

    live = [replace(crop("current", -1.1, -0.1), moving=True)]
    valid = crop("valid", -0.7, 0.3)
    overlap = crop("overlap", -0.9, 0.3)
    sliver = crop("sliver", -0.1, 0.1)
    assert pick([valid], points=points, live=live) == ["valid", "current"]
    assert pick([overlap, sliver], points=points, live=live) == ["current"]
    # Another angle on those two points would otherwise have substantial gain.
    other = scan("second", x=0.4, camera=replace(TARGET, fx=2000, fy=2000, cx=800))
    assert pick([other], points=points, live=live) == ["second", "current"]
    assert len(pick([valid, other], points=points, live=live)) == 2


@pytest.mark.parametrize(
    "behind, allowed", [(1, False), (2, False), (4, True)], ids=["couch", "edge", "wall"]
)
def test_strict_scan_behind_live_surface(behind, allowed):
    # Only the old camera, on the far side of the obstruction, sees the seat.
    points = np.array([[0.0, 0.0, -1 - behind]])
    triangles = np.array([[[-3.0, -3, z], [3, -3, z], [0, 3, z]] for z in (-1, -1 - behind)])
    mesh = Mesh(triangles, np.zeros((2, 3, 2)), RGB)
    live = replace(scan("now"), version=1)
    old = scan("seat", z=-1.25)
    args = TARGET, [live], [old], mesh, points, 2
    regular, _ = build.choose(*args)
    assert [c.frame.sensor for c in regular] == ["seat", "now"]
    chosen, _ = build.choose(*args, strict_scans=True)
    assert not chosen[-1].seen.any()
    assert [c.frame.sensor for c in chosen] == (["seat", "now"] if allowed else ["now"])
