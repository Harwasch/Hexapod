"""Offline Atlas context experiment. No network or provider configuration."""

import hashlib
import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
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
from sim.context.walk import extra, route, unseen_grid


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
    assert Counter(r["test"] for r in variants) == {1: 8, 2: 12, 3: 20, 4: 12, 5: 12, 6: 16}
    assert not any(r["layout"].startswith("fresh") for r in variants)
    base = [r for r in variants if r["layout"] == "base-1"]
    bound = [pool.bind(r) for r in base]
    assert len({h for _, h in bound}) == 6
    assert bound[0][1] == bound[6][1] != bound[-1][1]
    assert [p.source for p in bound[5][0].photos] == ["live", "scan"] * 4
    exact, raw, fit = [b for b, _ in bound[-3:]]
    assert all(len(b.photos) == 4 for b in (exact, raw, fit))
    p = fit.photos[0]
    room = layout("base-1")
    factor = depth_factor(p.camera, raw.photos[0].depth, textured(room.seed, room.boxes(False)), [])
    assert p.depth_scale == factor and p.depth_source == "estimated"
    np.testing.assert_array_equal(p.depth, raw.photos[0].depth * factor)
    assert exact.photos[0].depth_source == "sensor"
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
    assert len(history) == 9 and all(e["status"] == "done" and e["usd"] == 0 for e in history)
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
        "lpips_unseen": None,
        "drift": 0,
    }
    other = row | {"psnr": 22}
    assert table([row, other])["repeat_range"]["a"]["psnr"] == 2
    result = table([row, other | {"variant": "y"}])
    assert result["table"]["x"]["new"] == 1
    assert result["table"]["x"]["lpips_unseen"] is None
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
    assert orders == ["LLLL", "LLLLLLLL", "SSSSSSSSLLLLLLLL"]
    assert orders[2].endswith(orders[1]) and orders[1].endswith(orders[0])
    photo = pool.photos["L0"]
    duplicate = replace(photo, sensor_id="other")
    assert plan.frame_hash(photo) == plan.frame_hash(duplicate)
    assert plan.frame_hash(photo) != plan.frame_hash(replace(photo, depth=photo.depth * 2))
    assert plan.frame_hash(photo) != plan.frame_hash(replace(photo, camera=pool.pool.target))


def test_walk_uses_free_floor_and_shared_lens():
    room = layout("base-1")
    boxes = room.boxes(False)
    cameras = route(room.seed, boxes, room.target)
    assert len(cameras) == 60
    eyes = np.array([c.c2w[:3, 3] for c in cameras])
    assert np.all((1.3 <= eyes[:, 1]) & (eyes[:, 1] <= 1.8))
    assert all(c.size == (1280, 720) and c.fx == room.target.fx for c in cameras)
    for box in boxes[6:]:
        low, high = bounds([box])
        if high[1] > 0.03:
            floor = eyes[:, [0, 2]]
            assert not np.any(((floor > low[[0, 2]]) & (floor < high[[0, 2]])).all(1))
    assert np.all(np.ptp(eyes[:, [0, 2]], axis=0) > 2)


def test_strict_and_pgaps_geometry_only(pool, tmp_path, monkeypatch):
    # The current camera overlooks the old object's scan surface (0..49).
    # S0 sees it and a large gap. S1 sees only the gap plus exactly 5% overlap.
    x = np.arange(1000)
    masks = {
        "valid": x >= 0,
        "S0": (x < 50) | (x >= 500),
        "S1": (x >= 475) & (x < 600),
        "S2": (x >= 580) & (x < 609),
        "P0": x < 510,
        "P1": x < 519,
        **{f"L{i}": x < 500 for i in range(8)},
    }
    (tmp_path / "walk").mkdir()
    np.savez(tmp_path / "walk/visibility.npz", **masks)
    monkeypatch.setattr(pool, "folder", tmp_path)
    monkeypatch.setattr(pool, "photos", None)
    live = [f"L{i}" for i in range(8)]
    monkeypatch.setattr(pool, "meta", {"L": live, "S": ["S0", "S1", "S2"], "P": ["P0", "P1"]})
    assert pool.order("strict") == ["S1", *live[:4]]
    assert pool.order("pgaps+L8") == ["P1", *live]
    # P1 already shows the edge of the gap, S1 overlaps it and the live views by over 5%.
    assert pool.order("strict+pgaps+L8") == ["P1", *live]
    np.savez(tmp_path / "walk/visibility.npz", **masks | {"P1": x >= 1000, "P0": x >= 1000})
    assert pool.order("strict+pgaps+L8") == ["S1", *live]
    for i in range(8):
        masks[f"L{i}"] = masks["valid"]
    np.savez(tmp_path / "walk/visibility.npz", **masks)
    assert pool.order("strict+pgaps+L8") == live


def test_empty_strict_reuses_live_hash(pool, tmp_path, monkeypatch):
    live = {"recipe": "LLLL", "depth": "fit"}
    _, digest = pool.bind(live)
    monkeypatch.setattr(pool, "folder", tmp_path)
    (tmp_path / "walk").mkdir()
    full = np.ones(1000, bool)
    np.savez(
        tmp_path / "walk/visibility.npz", valid=full, S0=full, L0=full, L1=full, L2=full, L3=full
    )
    assert pool.bind(live | {"recipe": "strict"})[1] == digest


def test_scan_limit_and_marginal_gain():
    x = np.arange(1000)
    masks = {"valid": x >= 0, "L0": x < 100}
    for i in range(6):
        masks[f"S{i}"] = (x >= 100 + 20 * i) & (x < 110 + 21 * i)
    assert extra(masks, ["L0"], "S", 0.05) == ["S5", "S4", "S3", "S2"]
    masks["P0"] = (x >= 500) & (x < 510)
    masks["P1"] = (x >= 510) & (x < 519)
    assert extra(masks, ["L0"], "P", 1.0) == ["P0"]


def test_unseen_only_uses_current_coverage():
    x = np.arange(100).reshape(10, 10)
    masks = {"valid": x >= 0, "S0": x >= 0, "P0": x >= 0, "L0": x < 99}
    np.testing.assert_array_equal(unseen_grid(masks), x == 99)
    masks["L1"] = x == 99
    assert unseen_grid(masks) is None


def test_drawn_picture_hashes():
    # Integration fixture: the original simulated cases, never the paid outputs.
    cases = Path.home() / ".cache/draw-view/context/cases"
    if not cases.is_dir():
        pytest.skip("Original simulated rooms are not installed")
    ids = set()
    for name in LAYOUTS:
        if not name.startswith(("base-", "hard-")):
            continue
        pool = plan.Pool(cases / name)
        for row in plan.recipes(name, None):
            if row["test"] <= 3 and row["variant"] != "strict":
                _, digest = pool.bind(row)
                ids.add(plan.key(row | {"hash": digest}))
    assert len(ids) == 34
    assert hashlib.sha256(json.dumps(sorted(ids)).encode()).hexdigest() == (
        "1abb5909efd84dd17795d17f7d93da3fc2c65d04e288b0c393f8326e86f3c9c6"
    )
