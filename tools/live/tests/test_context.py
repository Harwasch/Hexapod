"""Offline Atlas context experiment. No network or provider configuration."""

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from draw.atlas import Atlas, AtlasError
from draw.build import depth_factor
from sim.context import plan, run
from sim.context.furnish import FIXED, MOVABLE, WALL, textured
from sim.context.layout import LAYOUTS, MIN_PIXELS, bounds, build, estimate, layout, outside, sample
from sim.context.report import table
from sim.context.score import Scene, changed, drift, reduced


@pytest.fixture(scope="module")
def pool(tmp_path_factory):
    root = tmp_path_factory.mktemp("bench")
    build(root, "base-1")
    return plan.Pool(root / "cases" / "base-1")


def test_layout_geometry_and_coverage(pool):
    m = pool.meta
    assert min(m["coverage"]) > 0.75
    assert min(m["pixels"]) >= MIN_PIXELS
    assert len(pool.photos) > len(m["S"]) + len(m["L"])
    assert layout("base-1").seed == m["seed"]
    earlier = layout("earlier-1")
    for key, c in earlier.cameras.items():
        if key.startswith("L"):
            assert outside(c, earlier.old[0] + earlier.new[0])
        if key.startswith("P"):
            assert not outside(c, earlier.new[0])
    hard = layout("hard-1")
    centre = np.array(hard.old[0][0].center)[[0, 2]]
    for key, c in hard.cameras.items():
        d = np.linalg.norm(c.c2w[[0, 2], 3] - centre)
        if key == "S0":
            assert d < 1.5
        if key.startswith("L"):
            assert d >= 3.6


def test_seeded_room_diversity_and_clearances():
    rooms = []
    for seed in range(300):
        room = sample(seed, "base", 1, MOVABLE[seed % len(MOVABLE)], False)
        if room:
            rooms.append(room)
        if len(rooms) == 24:
            break
    assert len(rooms) == 24
    subsets = set()
    for room in rooms:
        half = np.array(room.static[0].size)[[0, 2]] / 2
        fixed = room.static[6:]
        names = frozenset(b.name for b in fixed)
        assert 6 <= len(names) <= 10 and names <= set(FIXED)
        subsets.add(names)
        occupied = []
        for group in room.old + room.new + [[b for b in fixed if b.name == n] for n in names]:
            a = bounds(group)
            assert np.all(abs(a[:, [0, 2]]) < half)
            if group[0].name in WALL:
                assert np.min(half - abs(a[:, [0, 2]])) < 0.05
            if group[0].name != "rug":
                assert all(np.any(a[1] < b[0]) or np.any(b[1] < a[0]) for b in occupied)
                occupied.append(a)
        for c in (room.target, *room.cameras.values()):
            eye = c.c2w[:3, 3]
            assert np.all(abs(eye[[0, 2]]) < half) and 0 < eye[1] < room.static[1].center[1]
            assert all(np.any(eye < a[0]) or np.any(eye > a[1]) for a in occupied)
    assert len(subsets) > 12
    assert {r.static[0].name for r in rooms} == {"boards", "tiles", "carpet"}
    assert len({tuple(np.sign(r.target.c2w[[0, 2], 2])) for r in rooms}) == 4
    heights = [r.target.c2w[1, 3] for r in rooms]
    assert min(heights) < 1.85 and max(heights) > 2.26


def test_materials_follow_objects_across_turns():
    room = layout("base-1")
    mesh = textured(room.seed, room.boxes(False))
    np.testing.assert_array_equal(mesh.texture, textured(room.seed, room.boxes(True)).texture)
    tiles = mesh.texture.reshape(-1, 256, 768, 3)
    # Variance within a face excludes the different tints of adjacent faces.
    contrasts = tiles[:, :, 256:512, 0].std(axis=(1, 2))
    assert contrasts.min() < 4 and contrasts.max() > 10


def test_estimator_spatial_statistics(pool):
    stats = []
    edges = []
    for i in range(12):
        photo = pool.photos[f"L{i % 4}"]
        z = photo.depth
        raw = estimate(z, i)
        scaled = raw * np.median(z / raw)
        residual = scaled / z - 1
        band = cv2.dilate(z, np.ones((7, 7), "B")) - cv2.erode(z, np.ones((7, 7), "B")) > 0.2
        stats.append([np.median(raw / z), *np.percentile(abs(residual), [50, 90])])
        edges.append(np.median(abs(residual[band])))
        assert np.median(abs(np.diff(residual, axis=1))) < 0.002
    scale, median, p90 = np.median(stats, axis=0)
    assert 0.54 <= scale <= 0.57 and 0.014 <= median <= 0.03 and 0.05 <= p90 <= 0.10
    assert np.median(edges) > median
    np.testing.assert_array_equal(estimate(z, i), raw)


def test_plan_variants_and_production_fit(pool):
    variants = [r for name in LAYOUTS for r in plan.recipes(name, None)]
    assert Counter(r["test"] for r in variants) == {1: 8, 2: 12, 3: 16, 4: 12, 5: 12, 6: 8}
    assert not any(r["layout"].startswith("fresh") for r in variants)
    base = [r for r in variants if r["layout"] == "base-1"]
    bound = [pool.bind(r) for r in base]
    assert len({h for _, h in bound}) == 5
    assert bound[0][1] == bound[6][1] == bound[-1][1]
    assert [p.source for p in bound[5][0].photos] == ["live", "scan"] * 4
    exact, raw, fit = [b for b, _ in bound[-3:]]
    p = fit.photos[4]
    room = layout("base-1")
    factor = depth_factor(p.camera, raw.photos[4].depth, textured(room.seed, room.boxes(False)), [])
    assert p.depth_scale == factor and p.depth_source == "estimated"
    np.testing.assert_array_equal(p.depth, raw.photos[4].depth * factor)
    np.testing.assert_array_equal(exact.photos[0].depth, fit.photos[0].depth)
    assert exact.photos[4].depth_source == "sensor"
    assert all(p.exposure_gain == 1 for p in fit.photos)
    assert all(r["repeat"] == 1 for r in base if r["test"] != 1)
    with pytest.raises(ValueError):
        pool.order("LLLLL")


def test_adapter_order(pool, monkeypatch):
    monkeypatch.setattr("draw.atlas.os.environ", {})
    bundle, _ = pool.bind({"recipe": "LSLS", "depth": "fit"})
    now = datetime.now(UTC)
    ordered = run.OrderedAtlas("test", now)._ordered(bundle)
    assert [p.source for p in ordered] == ["live", "scan"] * 2
    assert [p.source for p in Atlas("test", now)._ordered(bundle)] == ["scan"] * 2 + ["live"] * 2


def test_scorer_and_drift(pool):
    scene = Scene.load(pool)
    probe = scene.probes[0]
    assert scene.score(scene.truth)["objects"][0]["verdict"] == "new"
    assert scene.score(scene.stale)["objects"][0]["verdict"] == "old"
    assert probe.judge((probe.empty + reduced(scene.truth)) / 2)["verdict"] == "unclear"
    shifted = np.roll(scene.truth, 3, axis=1)
    dx, dy = drift(scene.truth, shifted, changed(scene.truth, scene.stale))
    assert abs(dx - 3) < 0.5 and abs(dy) < 0.5
    assert scene.score(shifted)["objects"][0]["cm"] < 2.5


async def test_dry_resume_and_budget(pool, monkeypatch):
    root = pool.folder.parents[1]
    monkeypatch.setattr(plan, "LAYOUTS", ["base-1"])
    rows = plan.plan(root)
    monkeypatch.setattr(run, "OrderedAtlas", None)
    await run.run(root, rows, True)
    await run.run(root, rows, True)
    ledger = root / "dry/simulated.json"
    history = json.loads(ledger.read_text())
    assert len(history) == 8 and all(e["status"] == "done" and e["usd"] == 0 for e in history)
    assert not (root / "ledger.json").exists()
    model = run.Fake(pool.folder)
    with pytest.raises(RuntimeError, match="cap"):
        await run.submit(model, pool.pool, ledger, history * 10, root / "no.png")
    with pytest.raises(ValueError, match="simulated"):
        await run.submit(
            model, replace(pool.pool, simulated=False), ledger, history, root / "no.png"
        )
    with pytest.raises(ValueError, match="differ"):
        await run.run(root, [rows[0] | {"hash": "wrong"}], True)
    run.save(ledger, [{"status": "pending"}])
    with pytest.raises(RuntimeError, match="Unresolved"):
        await run.run(root, rows, True)


@pytest.mark.parametrize("leftover", [0, 1])
async def test_reserve_before_submission_and_stop(pool, tmp_path, monkeypatch, leftover):
    ledger = tmp_path / "ledger.json"
    model = run.Fake(pool.folder)

    async def draw(bundle):
        assert json.loads(ledger.read_text())[0]["status"] == "pending"
        if not leftover:
            raise AtlasError("timeout", None, "private")
        return await run.Fake(pool.folder).draw(bundle)

    cleanup = AsyncMock()
    monkeypatch.setattr(model, "draw", draw)
    monkeypatch.setattr(model, "retry_cleanup", cleanup)
    monkeypatch.setattr(model, "leftover", leftover)
    with pytest.raises(RuntimeError, match="Stopped"):
        await run.submit(model, pool.pool, ledger, [], tmp_path / "picture.png")
    cleanup.assert_awaited_once()
    row = json.loads(ledger.read_text())[0]
    assert row["leftover"] == leftover
    assert row["status"] == ("done" if leftover else "blocked")
    assert "private" not in ledger.read_text()


def test_pairs_and_repeat_range():
    row = {
        "layout": "a",
        "variant": "x",
        "objects": [{"verdict": "new", "cm": 3}],
        "psnr": 20,
        "psnr_changed": 10,
        "lpips": 0.1,
        "lpips_changed": 0.3,
        "drift": 0,
    }
    other = row | {"psnr": 22}
    assert table([row, other])["repeat_range"]["a"]["psnr"] == 2
    result = table([row, other | {"variant": "y"}])
    assert result["table"]["x"]["new"] == 1
    assert result["paired"]["a"]["y minus x"]["psnr"] == 2


def test_gap_recipe_only_adds_scan_geometry(pool):
    from draw.build import Candidate
    from draw.frames import Frame
    from sim.context.layout import gaps

    def candidate(key, indices):
        photo = pool.photos[key]
        frame = Frame(key, 0, photo.rgb, photo.camera, moving=photo.source == "live")
        seen = np.zeros(200, bool)
        seen[indices] = True
        return Candidate(frame, photo.camera, seen, 1)

    live = [candidate("L0", [0, 1, 2])]
    scans = [candidate("S0", [1, 2]), candidate("S1", [2, 3, 4]), candidate("S2", [3, 4, 5])]
    assert gaps(scans, live) == ["S1"]


def test_nested_sets_and_distinct_payloads(pool):
    orders = [r["recipe"] for r in plan.recipes("big-1", None)]
    assert orders == ["SSLL", "SSSSLLLL", "SSSSSSSSLLLLLLLL"]
    assert set(pool.order(orders[0])) < set(pool.order(orders[1]))
    photo = pool.photos["L0"]
    duplicate = replace(photo, sensor_id="other")
    assert plan.frame_hash(photo) == plan.frame_hash(duplicate)
    assert plan.frame_hash(photo) != plan.frame_hash(replace(photo, depth=photo.depth * 2))
    assert plan.frame_hash(photo) != plan.frame_hash(replace(photo, camera=pool.pool.target))
