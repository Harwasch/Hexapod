from collections import Counter

import pytest

from ground_cloud import CORE, FLOORS, HEIGHTS, TEXTURED, residuals, scenes, score


def test_revision_uses_disjoint_scenes_and_six_thousand_core_changes():
    study = list(scenes(False))
    sample = list(scenes(True))
    assert len({s["seed"] for s in study}) == len(study) == 12240
    assert not {s["seed"] for s in sample}.intersection(s["seed"] for s in study)
    cases = Counter((s["floor"], s["object"]) for s in study if s["object"] in CORE)
    assert cases == Counter({(f, k): 200 for f in FLOORS for k in CORE})


def test_camera_residuals_preserve_lost_pictures_and_demand_required_mode():
    partial = dict(mapOnly=False, n=2, flight="flying", cameraLock=False)
    fix = dict(partial, cameraLock=True, lock=True, cameraResidual=[0.01, 0, 0],
               exposureRotation=[0, 0, 0, 1], trackedRotation=[0, 0, 0, 1],
               stamp=1.1, time=1.2, allowance=0.06, velocityError=0.1)
    lost, point = residuals([partial, fix])
    assert "offset" not in lost
    assert point["offset"] == [0.01, 0, 0]
    assert point["rotation"] == [0, 0, 0, 1]
    assert point["sigma"] == pytest.approx(0.02)
    assert point["age"] == pytest.approx(0.1)
    with pytest.raises(ValueError):
        list(residuals([dict(fix, mapOnly=True)]))


def test_changed_pass_fails_the_study_even_without_a_passing_empty_pair():
    template = dict(floor="plain", pitch="-50", height="1.5", reference="similar", speed="0",
                    object="wire5", paired="-1", seconds="0.5", cpu="3", us="6")
    assert score([template])
    assert not score([dict(template, seconds="-1")])


def test_unique_match_and_geometry_are_diagnostics_only(capsys):
    row = dict(floor="wood", pitch="-50", height="1.75", reference="climb", speed="0",
               object="clean", paired="-1", seconds="-1", status="unmatched", total=120,
               cpu="3", us="6", seen=30, fits=23, mapped=30, resolves=29, overlap=22, unique=10,
               counts="unmatched-4=20|changedOrPoorQuality-8=10")
    score([row])
    output = capsys.readouterr().out
    assert "floor wood | 0/1" in output
    assert "1.75 | 30 | 30 | 23 | 29 | 30 | 22 | 10" in output


def test_missing_coverage_or_a_single_miss_blocks_full_acceptance():
    from ground_cloud import acceptance

    rows = [dict(s, seconds=-1) for s in scenes(False)]
    assert any("80%" in x for x in acceptance(rows))
    for r in rows:
        if r["object"] == "clean" and r["floor"] != "plain" and r["height"] == 1.75:
            r["seconds"] = 1
    assert not acceptance(rows)
    for r in rows:
        if r["object"] == "clean" and r["floor"] == "soil":
            r["seconds"] = 1 if r["height"] == 1.9 else -1
    assert any("common height" in x for x in acceptance(rows))
    rows[0]["seconds"] = 1
    assert "core changes" in acceptance(rows)
    assert acceptance(rows[1:])


def test_neighbouring_scenes_cover_separate_track_windows():
    from ground_cloud import eligible

    a, b = list(scenes(True))[:2]
    trace = [dict(offset=[0, 0, 0], sigma=0.02, velocitySigma=0.1, age=0.1)] * 566
    assert eligible(a, trace) == eligible(b, trace) == 30
    first = a["seed"] % 537
    trace[first:first+30] = [dict(offset=[0, 0, 0], sigma=0.04, velocitySigma=0.1, age=0.1)] * 30
    assert eligible(a, trace) == 30
    trace[first:first+30] = [dict(offset=[0, 0, 0], sigma=0.1, velocitySigma=0.1, age=0.1)] * 30
    assert eligible(a, trace) == 0
    assert eligible(b, trace) == 30


def test_each_height_covers_every_floor_and_attack_at_both_angles():
    sample = list(scenes(True))
    assert len(sample) == 60
    for height in HEIGHTS:
        for pitch in (-50, -55):
            subset = [r for r in sample if r["height"] == height and r["pitch"] == pitch
                      and r["floor"] in TEXTURED]
            assert {r["floor"] for r in subset} == set(TEXTURED)
            assert {r["reference"] for r in subset} == {"climb"}
            assert {r["object"] for r in subset} == set(CORE)
