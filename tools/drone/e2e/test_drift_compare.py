import pytest

import drift_compare as drift


def tick(i, x, right=0, **kwargs):
    return dict(i=i, time=i/20, truth=[x, 1.2, 0], flight="flying",
                sticks=dict(right=right, forward=0, turn=0), action="none", **kwargs)


def test_drift_uses_first_opposing_order_before_impact():
    rows = [tick(0, 0.0), tick(1, 0.1, .1), tick(2, .3, -.05), tick(3, .35),
            tick(4, .40, -.05)]
    result = drift.excursion(rows, 3)
    assert result == (.3, 2)
    assert drift.excursion(rows, 2) == (.3, None)
    assert drift.excursion(rows[:2], None) == (.1, None)


def test_refuse_an_unverified_probe_or_a_disagreement_on_contact():
    t = tick(0, .12, minimum=.2, driftProbe=dict(reproduced=False, contact=False))
    with pytest.raises(ValueError, match="replay"):
        drift.first_contact([t], False, True)
    t["driftProbe"]["reproduced"] = True
    with pytest.raises(ValueError, match="contact"):
        drift.first_contact([t], True, True)
    t["driftProbe"]["contact"] = True
    assert drift.first_contact([t], True, True) == 0


def test_paired_run_has_exactly_the_requested_flights(tmp_path, monkeypatch):
    import json

    def build(path, refs, *args):
        assert refs["A"] == "81e0b7f2a" and refs["C"] == "ea9853aa5"
        path.mkdir(parents=True, exist_ok=True)
        (path / "pilot").touch()
        (path / "refs.json").write_text(json.dumps(refs))

    def battery(base, site, seconds, **options):
        wind = json.loads(options["inputs"].read_text())
        assert set(wind) == {"wind", "legacy_air", "legacy_picture"}
        assert wind["legacy_air"] == wind["legacy_picture"] == 1
        assert options["timeout_seconds"] == (100 if seconds == 30 else 200)
        return site, options["ceiling"], seconds, wind["wind"]

    calls = []
    monkeypatch.setenv("SORTIE_DRIFT_PROBE", "0")
    monkeypatch.setenv("SORTIE_MASK_CACHE", str(tmp_path))
    monkeypatch.setattr(drift.batch, "compile_pilot", build)
    monkeypatch.setattr(drift.batch, "fly", battery)
    monkeypatch.setattr(drift, "measure", lambda data, *args: calls.append(data))
    for seconds in (30, 110):
        drift.fly(tmp_path, "new", seconds)
    assert len(set(calls)) == len(calls) == 60
    assert {c[3] for c in calls if c[2] == 110} == {.1, .15, .2, .3, .45}
    assert {c[3] for c in calls if c[2] == 30} == {.05, .1, .15, .2, .25, .3, .35, .4, .45, .675}
    assert {c[0] for c in calls} == {"homes:1", "homes:4"}
    assert {c[1] for c in calls} == {None, "map,pose"}
