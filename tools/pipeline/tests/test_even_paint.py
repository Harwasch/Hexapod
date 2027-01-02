"""Patches are evened out without leaving the colours their photos show."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_mesh_lods import context, fake_openmvs, textured_obj

import even_paint
import lidar_surface
import mesh_lods
import model_scan
import synthetic_scene
from contracts import StageContext
from even_paint import F64, I32, U8, Bool


def strip(n: int = 40) -> tuple[F64, I32, F64, Bool]:
    """A flat strip of two rows, painted as two patches with a gap between them on the page."""
    x, y = np.meshgrid(np.arange(n + 1), [0, 1, 2])
    v = np.c_[x.ravel(), y.ravel(), np.zeros(x.size)] / 10
    faces = []
    for r in range(2):
        for i in range(n):
            a = r * (n + 1) + i
            faces += [(a, a + 1, a + n + 1), (a + 1, a + n + 2, a + n + 1)]
    f = np.array(faces, np.int32)
    right = v[f][:, :, 0].mean(1) > n / 20
    uv = np.stack([v[f][..., 0] / (n / 10) * 0.9 + 0.02, v[f][..., 1] * 2 + 0.2], -1)
    uv[right, :, 0] += 0.05
    return v, f, uv, right


def graph() -> tuple[I32, I32, I32, I32, Bool]:
    _, f, uv, right = strip()
    patch, node = even_paint.joined(f, uv, np.zeros(len(f), np.int32))
    vertex = np.zeros(node.max() + 1, np.int32)
    vertex[node.ravel()] = f.ravel()
    return f, patch, node, vertex, right


def test_patches_split_where_the_page_does() -> None:
    f, patch, node, _, right = graph()
    assert len(set(patch[right])) == len(set(patch[~right])) == 1 and patch[0] != patch[-1]
    inner, meets = even_paint.links(f, node)
    assert len(meets) == 3 and node.max() + 1 == 3 * 41 + 3
    assert not {tuple(sorted(m)) for m in meets} & {tuple(i) for i in inner}


def test_identical_coordinates_on_different_pages_still_split() -> None:
    v, f, _, right = strip()
    patch, node = even_paint.joined(f, v[f, :2], right.astype(np.int32))
    assert len(np.unique(patch)) == 2
    _, meets = even_paint.links(f, node)
    assert len(meets) == 3


def test_a_drifting_patch_comes_back_to_its_photos() -> None:
    f, _, node, vertex, dark = graph()
    inner, meets = even_paint.links(f, node)
    c = np.full((len(vertex), 3), 100.0)
    c[node[dark].ravel()] = 60
    seen = np.ones(len(vertex), bool)
    photos = np.full_like(c, 100)
    x = even_paint.solve(c, photos - c, seen, inner, meets, 0.03)
    assert abs(c + x - 100).max() < 1
    # Without photos to hold to, both patches only meet somewhere in between.
    free = even_paint.solve(c, photos - c, ~seen, inner, meets, 0.03)
    assert abs((c + free)[meets[:, 0]] - (c + free)[meets[:, 1]]).max() < 2
    assert abs(c + free - 100).max() > 10


def test_nothing_is_painted_beyond_its_photos() -> None:
    c, x = np.full((2, 3), 100.0), np.full((2, 3), 90.0)
    low, high = np.full((2, 3), 95.0), np.full((2, 3), 120.0)
    got = even_paint.bounded(c, x, low, high, np.array([True, False]))
    assert (c[0] + got[0] == 120 + even_paint.ROOM).all() and (got[1] == even_paint.LOOSE_MAX).all()
    assert (even_paint.bounded(c, -x, low, high, np.array([True, False]))[:, 0] == [-10, -20]).all()


def test_a_border_strip_closes_the_gap_and_leaves_the_middle() -> None:
    v, f, _, _ = strip()
    _, _, node, vertex, dark = graph()
    inner, meets = even_paint.links(f, node)
    c = np.full((len(vertex), 3), 100.0)
    c[node[dark].ravel()] = 60
    use = np.ones(len(vertex), bool)
    x = even_paint.strips(c, use, inner, meets, vertex, v, 0.35)
    assert np.allclose((c + x)[meets], 80)
    away = abs(v[vertex, 0] - v[vertex[meets[0, 0]], 0])
    assert np.allclose(x[away > 0.36], 0)
    beside = np.isclose(away, 0.1)
    assert ((abs(x[beside]) > 10) & (abs(x[beside]) < 20)).all()
    use[node[dark].ravel()] = False
    assert np.allclose(even_paint.strips(c, use, inner, meets, vertex, v, 0.35), 0)


def test_smoothing_never_draws_from_an_unseen_neighbour() -> None:
    values = np.repeat([[0.0], [20.0], [100.0], [40.0]], 3, axis=1)
    inner = np.array([[0, 1], [1, 2], [2, 3]])
    got = even_paint.smooth(values, np.array([True, True, False, True]), inner)
    assert got[:, 0].tolist() == [10, 10, 100, 40]


def test_photo_ranges_keep_even_and_odd_medians_across_batches() -> None:
    samples = [
        (np.array([0, 32768], np.int32), np.array([[255, 5, 40], [7, 5, 20]], np.uint8)),
        (np.array([0, 32768], np.int32), np.array([[200, 2, 42], [0, 6, 30]], np.uint8)),
        (np.array([32768], np.int32), np.array([[5, 9, 4]], np.uint8)),
    ]
    got = even_paint._colours(samples, 32769)
    assert got.count[[0, 1, -1]].tolist() == [2, 0, 3]
    assert got.middle[[0, 1, -1]].tolist() == [[227.5, 3.5, 41], [0, 0, 0], [5, 6, 20]]
    assert got.low[-1].tolist() == [0, 5, 4]
    assert got.high[-1].tolist() == [7, 9, 30]


def test_the_empty_spot_stays_exactly_grey_even_with_a_neighbour_correction() -> None:
    page = np.full((8, 8, 3), 128, np.uint8)
    assert int(model_scan.EMPTY_COLOR) == 0x808080
    uv = np.full((1, 3, 2), 0.5)
    _, use = even_paint.painted(page, uv, np.array([[0, 1, 2]]))
    assert not use.any()
    page[0, 0] = [254, 20, 40]
    even_paint._apply(page, np.full(page.shape, 12.0, np.float32))
    assert page[0, 0].tolist() == [255, 32, 52]
    assert (page.reshape(-1, 3)[1:] == 128).all()


@pytest.fixture(autouse=True)
def packages(monkeypatch: pytest.MonkeyPatch) -> None:
    """The mesh image has Open3D; the machine that tests may not."""
    monkeypatch.setattr(even_paint, "_packages", lambda: None)


def _photos(work: Path, v: F64, f: I32, threads: int) -> even_paint.Photos:
    middle = np.full_like(v, 118.0)
    return even_paint.Photos(middle, middle - 4, middle + 4, np.full(len(v), 3, np.int32))


def _change(page: U8, faces: F64, x: F64) -> None:
    even_paint._apply(page, np.broadcast_to(x[0, 0], page.shape).astype(np.float32))


FLAGS = ["--global-seam-leveling", "0", "--local-seam-leveling", "0"]


def test_the_default_only_runs_ordinary_paint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_openmvs(monkeypatch, faces=4)
    ctx = context(tmp_path)
    model_scan.openmvs(ctx)
    commands = [cmd for cmd, _ in calls if cmd[0] == "TextureMesh"]
    assert len(commands) == 1 and not set(FLAGS[::2]).intersection(commands[0])
    assert "even paint" not in ctx.log_path.read_text()


def test_a_missing_package_costs_no_second_painting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing() -> None:
        raise ModuleNotFoundError("No module named 'open3d'")

    calls = fake_openmvs(monkeypatch, faces=4)
    monkeypatch.setattr(even_paint, "_packages", missing)
    ctx = context(tmp_path, even_paint=True)
    model_scan.openmvs(ctx)
    (command,) = [cmd for cmd, _ in calls if cmd[0] == "TextureMesh"]
    assert not set(FLAGS[::2]).intersection(command)
    assert "packages failed (ModuleNotFoundError)" in ctx.log_path.read_text()


def test_the_quick_build_is_painted_once_the_usual_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_openmvs(monkeypatch, faces=4)
    monkeypatch.setattr(even_paint, "paint", lambda *_: pytest.fail("evened a quick build"))

    def surface(_: Path, __: Path, target: Path, **___: float) -> dict[str, int]:
        target.write_text("surface")
        target.with_name("scene.mvs").write_text("scene")
        return {}

    monkeypatch.setattr(lidar_surface, "build", surface)
    ctx = context(tmp_path, even_paint=True, surface="lidar", refine=False)
    lidar = tmp_path / "lidar.npz"
    lidar.touch()
    monkeypatch.setattr(StageContext, "has_input", lambda *_: True)
    given = StageContext.input
    monkeypatch.setattr(
        StageContext, "input", lambda c, name: lidar if name == "lidar.npz" else given(c, name)
    )
    model_scan.openmvs(ctx)
    assert len([cmd for cmd, _ in calls if cmd[0] == "TextureMesh"]) == 1


@pytest.mark.parametrize(("factor", "width"), [(None, 0.01), (0.5, 0.02)])
def test_only_the_fine_atlas_uses_the_strip_in_camera_units(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, factor: float | None, width: float
) -> None:
    calls = fake_openmvs(monkeypatch, faces=2_000_000)
    ctx = context(tmp_path, even_paint=True, threads=2)
    assert not ctx.has_input("lidar.npz")
    if factor is not None:
        size = {"factor": factor, "reason": None, "centre": [0.0, 0.0, 0.0]}
        monkeypatch.setattr(mesh_lods, "_true_size", lambda ctx: size)
    widths: list[float] = []
    strips = even_paint.strips

    def record(c: F64, use: Bool, inner: I32, meets: I32, vertex: I32, v: F64, width: float) -> F64:
        widths.append(width)
        return strips(c, use, inner, meets, vertex, v, width)

    monkeypatch.setattr(even_paint, "strips", record)
    monkeypatch.setattr(even_paint, "shown", _photos)
    monkeypatch.setattr(even_paint, "spread", _change)
    mesh_lods.build(ctx)
    fine, coarse = [cmd for cmd, _ in calls if cmd[0] == "TextureMesh"]
    assert fine[-4:] == FLAGS and "--global-seam-leveling" not in coarse
    assert widths == [width]
    assert "outside_after" in ctx.log_path.read_text()


@pytest.mark.parametrize("failure", ["texture", "read", "pages", "replace"])
def test_failure_discards_the_whole_attempt_before_ordinary_paint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    ctx = context(tmp_path, even_paint=True, threads=1)
    work = ctx.work_dir
    commands: list[list[str]] = []
    pages: list[U8] = []
    originals: list[object] = []

    def texture(ctx: StageContext, command: list[str]) -> None:
        commands.append(command)
        if len(commands) == 2:
            assert not list(work.glob("atlas*"))
            textured_obj(work, "atlas", 1)
            return
        (work / "high.ply").write_text("rebuilt")
        obj = textured_obj(work, "atlas", 2)
        if failure == "texture":
            raise RuntimeError("painting failed")
        if failure == "read":
            obj.write_text("broken")

    def spread(page: U8, faces: F64, x: F64) -> None:
        pages.append(page)
        _change(page, faces, x)
        if failure == "pages" and len(pages) == 2:
            # The first page is ready, but its original is still in place.
            with Image.open(next(work.glob("atlas*00*.png"))) as original:
                originals.append(original.getpixel((0, 0)))
            raise RuntimeError("second page failed")

    replace = Path.replace

    def fail_second(path: Path, target: Path) -> Path:
        if "01_map" in path.name:
            raise OSError("cannot replace page")
        return replace(path, target)

    if failure == "replace":
        monkeypatch.setattr(Path, "replace", fail_second)
    monkeypatch.setattr(model_scan, "texture", texture)
    monkeypatch.setattr(StageContext, "run", lambda *_: None)
    monkeypatch.setattr(even_paint, "shown", _photos)
    monkeypatch.setattr(even_paint, "spread", spread)
    obj = model_scan.openmvs(ctx)
    assert commands[0] == [*commands[1], *FLAGS]
    assert obj.is_file() and len(list(work.glob("*.png"))) == 1
    assert (work / "high.ply").read_text() == "rebuilt"
    assert not any(p.is_dir() for p in work.iterdir())
    if failure == "pages":
        assert originals == [(0, 10, 10)]
    assert len(pages) == (2 if failure in ("pages", "replace") else 0)
    assert ctx.log_path.read_text().count("even paint:") == 1


def _cameras(work: Path) -> None:
    poses = [(np.eye(3), np.array([x, 0.1, -5.0])) for x in (1.9, 2.1)]
    # The outer edges project 16.8 pixels above and below centre at the comparison size.
    # Both rows of pixel centres land inside the strip.
    synthetic_scene.write_model(work / "sparse", poses, width=480, height=360, focal=420.0)
    (work / "images").mkdir()
    for i, colour in enumerate([(116, 108, 100), (120, 112, 104)]):
        Image.new("RGB", (480, 360), colour).save(work / "images" / f"frame_{i:04d}.jpg", "PNG")


def test_photos_only_count_where_the_surface_is_visible(tmp_path: Path) -> None:
    pytest.importorskip("open3d")
    _cameras(tmp_path)
    v, f, _, _ = strip()
    # An identical strip directly behind the first one.
    points = np.vstack([v, v + np.array([0, 0, 1])])
    faces = np.vstack([f, f + len(v)])
    photos = even_paint.shown(tmp_path, points, faces, 2)
    assert photos.count[60] == 2
    assert photos.middle[60].tolist() == [118, 110, 102]
    assert not photos.count[len(v) :].any()


def test_a_dark_patch_is_repainted_the_same_with_one_or_two_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("open3d")
    v, f, uv, right = strip()

    def run(ctx: StageContext, argv: list[str]) -> None:
        if argv[0] != "TextureMesh":
            return
        work = ctx.work_dir
        lines = ["mtllib atlas.mtl", *(f"v {x} {y} {z}" for x, y, z in v)]
        lines += [f"vt {a} {b}" for a, b in uv.reshape(-1, 2)]
        materials = []
        for i, (own, suffix, colour) in enumerate(
            [(~right, "jpg", (118, 110, 102)), (right, "png", (60, 20, 10))]
        ):
            path = work / f"atlas_{i}.{suffix}"
            page = np.full((200, 400, 3), colour, np.uint8)
            page[96:112, 256:272] = 128
            Image.fromarray(page).save(path, quality=100)
            materials += [f"newmtl p{i}", f"map_Kd {path.name}"]
            lines.append(f"usemtl p{i}")
            for face in np.flatnonzero(own):
                lines.append(
                    "f " + " ".join(f"{a + 1}/{3 * face + b + 1}" for b, a in enumerate(f[face]))
                )
        (work / "atlas.obj").write_text("\n".join(lines))
        (work / "atlas.mtl").write_text("\n".join(materials))

    monkeypatch.setattr(StageContext, "run", run)
    results = []
    for threads in (1, 2):
        ctx = context(tmp_path, even_paint=True, threads=threads)
        if threads == 1:
            _cameras(ctx.work_dir)
        obj = model_scan.openmvs(ctx)
        line = ctx.log_path.read_text().splitlines()[-1]
        report = json.loads(line.removeprefix("even paint: "))
        assert report["seen"] > 0.5
        assert report["outside_before"] > 0.4 and report["outside_after"] < 0.02
        assert {"shown", "pages", "solve"} <= report["seconds"].keys()
        _, pages = mesh_lods._materials(obj)
        results.append([p.read_bytes() for p in pages.values()])
        with Image.open(pages["p0"]) as light, Image.open(pages["p1"]) as dark:
            assert light.format == "JPEG" and dark.format == "PNG"
            assert light.getpixel((262, 107)) == dark.getpixel((262, 107)) == (128, 128, 128)
            assert np.max(abs(np.array(light)[90:150, 40:160].astype(int) - [118, 110, 102])) < 8
            assert np.max(abs(np.array(dark)[90:150, 280:360].astype(int) - [118, 110, 102])) < 12
    assert results[0] == results[1]
