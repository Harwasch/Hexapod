import json
import subprocess

import batch
import ceilings
import pytest


def test_only_explicit_ceiling_reaches_the_pilot(tmp_path, monkeypatch):
    monkeypatch.setenv("SORTIE_CEILING", "all")
    seen = []

    def launch(cmd, **kw):
        seen.append(kw["env"].get("SORTIE_CEILING"))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(batch.subprocess, "run", launch)
    ordinary = batch.fly(tmp_path, "home:1", 5)
    assert not (ordinary / "ceiling.json").exists()
    for n, mode in enumerate(ceilings.ARMS, 2):
        key = f"home:{n}"
        folder = batch.fly(tmp_path, key, 5, ceiling=mode)
        for p in folder.iterdir():
            assert ceilings.WARNING in p.read_text()
        with pytest.raises(ValueError, match="ceiling"):
            batch.fly(tmp_path, key, 5)
    assert seen == [None, *ceilings.ARMS]
    with pytest.raises(ValueError):
        batch.fly(tmp_path, "home:1", 5, ceiling="all", land_person="yes:4")


def test_shared_score_and_motion_clock_include_refusals_and_reserve(tmp_path):
    folder = tmp_path / "home-3"
    folder.mkdir()
    data = {
        "coarse": 0.92,
        "close": 0.55,
        "surface": 0.4,
        "room": {"coarse": 0.93, "close": 0.56},
        "time": 0.4,
        "landed": True,
        "launch": 0.25,
        "truncated": False,
        "contact": False,
        "remaining": 71,
        "shots": 2,
        "last": "landed",
        "ceiling": ceilings.label("tour"),
    }
    file = folder / "outcome.json"
    file.write_text(json.dumps(data))
    with (folder / "ticks.jsonl").open("w") as log:
        for i, yaw in enumerate([0, 0.01, 0.01, 0.01]):
            print(
                json.dumps(
                    {
                        "i": i,
                        "ceiling": data["ceiling"],
                        "time": 0.25 + i * 0.05,
                        "action": "none",
                        "flight": "flying",
                        "sticks": {"turn": 0},
                        "coarse": 0.92,
                        "reason": "blocked" if i == 0 else "explorer",
                        "causes": ["edge"] if i == 0 else [],
                        "truth": [0, 1, i * 0.01],
                        "trueYaw": yaw,
                        "rate": [0.1 if i == 2 else 0.05, 0, 0],
                    }
                ),
                file=log,
            )
    assert not ceilings.report(tmp_path, ["home:3"], "tour")
    value = json.loads((tmp_path / "ceiling-report.json").read_text())[0]
    assert value["moving"] == value["turning"] == value["hovering"] == 0.05
    assert value["refusals"] == {"blocked": 0.05} and value["conditions"] == {
        "edge": 0.05
    }
    assert value["metres"] == pytest.approx(0.03)
    assert value["close"] == data["close"] and value["room"] == data["room"]
    assert value["batteriesTo90"] == 1
    for failed in [
        {"landed": False, "truncated": True},
        {"contact": True},
        {"remaining": 19},
    ]:
        file.write_text(json.dumps(data | failed))
        assert ceilings.measure(folder, "tour")["batteriesTo90"] is None
    with pytest.raises(ValueError, match="Mixed"):
        ceilings.measure(folder, None)


def test_battery_continuation_needs_a_real_return_and_progress(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import ceiling_matrix

    for file in ["pilot", "refs.json"]:
        (tmp_path / file).write_text("fixture")
    root = tmp_path / "tour" / "home-3"
    root.mkdir(parents=True)
    source = root / "tour.json"
    source.write_text("checkpoint")
    seen = []

    def fly(out, key, *args, **kwargs):
        seen.append(kwargs["tour_prefix"].read_text())
        dest = out / key.replace(":", "-")
        dest.mkdir()
        (dest / "outcome.json").write_text('{"tourEnd":"tour complete"}')
        return dest

    monkeypatch.setattr(batch, "fly", fly)
    monkeypatch.setattr(ceilings, "report", lambda *args: False)
    valid = {
        "tourEnd": "battery return",
        "tourVisited": 2,
        "landingError": 0.01,
        "landed": True,
        "contact": False,
        "remaining": 24,
    }
    with ThreadPoolExecutor(1) as pool:
        for change in [
            {"remaining": 19},
            {"landed": False},
            {"contact": True},
            {"tourVisited": 0},
            {},
        ]:
            (root / "outcome.json").write_text(json.dumps(valid | change))
            assert ceiling_matrix.continue_tours(tmp_path, ["home:3"], pool) == bool(
                change
            )
    assert seen == ["checkpoint"]


def test_matrix_flies_the_chosen_arms_in_order(tmp_path, monkeypatch):
    import ceiling_matrix

    def compile_pilot(out, *args, **kwargs):
        out.mkdir(parents=True, exist_ok=True)
        for name in ("pilot", "refs.json"):
            (out / name).write_text("fixture")

    seen = []
    monkeypatch.setattr(batch, "compile_pilot", compile_pilot)
    monkeypatch.setattr(
        batch, "fly", lambda out, key, *a, **kw: seen.append((out.name, kw["ceiling"]))
    )
    monkeypatch.setattr(ceilings, "report", lambda *args: False)

    def order(*arms):
        seen.clear()
        ceiling_matrix.run(tmp_path / str(len(arms)), ["f66b93ba7"], 1, "home", *arms)
        return list(dict.fromkeys(seen))

    assert order(["mappose", "base", "distance"]) == [
        ("mappose", "mappose"),
        ("base", None),
        ("distance", "distance"),
    ]
    assert [a for a, _ in order()] == ["base", "map", "pose", "map,pose", "all", "tour"]


def test_unsafe_distance_counts_contacts_without_earning_targets(tmp_path):
    arm = "distance-tight"
    assert "UNSAFE" in ceilings.label(arm)
    folder = tmp_path / "homes-1"
    folder.mkdir()
    outcome = {
        "ceiling": ceilings.label(arm),
        "launch": 0.25,
        "landed": True,
        "contact": True,
        "remaining": 80,
        "time": 0.25,
        "surface": 1,
        "coarse": 1,
        "close": 1,
        "room": {"coarse": 1, "close": 1},
        "truncated": False,
        "last": "landed",
    }
    (folder / "outcome.json").write_text(json.dumps(outcome))
    tick = {"i": 0, "time": 0.25, "ceiling": ceilings.label(arm), "coarse": 1}
    (folder / "ticks.jsonl").write_text(json.dumps(tick))
    assert ceilings.report(tmp_path, ["homes:1"], arm)
    assert "Contacts in 1 of 1" in (tmp_path / "ceiling.md").read_text()
    (folder / "outcome.json").write_text(json.dumps(outcome | {"contact": False}))
    assert ceilings.measure(folder, arm)["surface90"] is None


def test_floor_plan_sets_are_fixed_and_disjoint():
    import ceiling_matrix as matrix

    assert {k: list(v) for k, v in matrix.SETS.items()} == {
        "develop": list(range(1, 17)),
        "check": list(range(17, 25)),
        "final": list(range(25, 41)),
    }
    with pytest.raises(ValueError, match="homes"):
        matrix.run(None, [], 1, "home", plan_set="develop")
