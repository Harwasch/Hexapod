import json

import pytest

import assumptions
import sensitivity


def test_every_stress_has_a_matched_single_and_joint_trial(tmp_path):
    cases = sensitivity.treatments()
    assert not cases["default"]
    assert cases["all"] == {key: r["worst"] for key, r in assumptions.inventory().items() if r["worse"] != "fixed"}
    for name, value in cases["all"].items():
        assert cases[name] == {name: value}
    for name, changes in cases.items():
        if name not in {"default", "all"}:
            assert len(changes) == 1
        file = tmp_path / name
        file.write_text(json.dumps(changes))
        assumptions.settings(file)
    assert cases["brake-30"]["brake"] == pytest.approx(0.7 * 1.2)
    assert cases["delay-ref"] == {"command_delay": 0.35}
    assert cases["delay+50"] == {"command_delay": 0.525}
    assert cases["wind+50"]["wind"] == pytest.approx(1.5 * 0.45)
    assert cases["stick_tau"]["stick_tau"] == pytest.approx(1.5 * 0.075)
    for n in range(5, 45, 5):
        assert sensitivity.treatments(True)[f"wind-{n:02d}"] == cases[f"wind-{n:02d}"] == {"wind": n / 100}
    assert len(sensitivity.SITES) == 12


def test_cost_pairs_arm_site_and_room_before_legacy_site():
    base = dict(case="default", site="homes:1", arm="real", room_surface=0.7,
                home_surface=0.3, minimum=1, contact=False, refused=1, wrong=0, sure=1, launched=1)
    house = base | dict(case="wind", room_surface=0.5, home_surface=0.9, minimum=0.1)
    factory = base | dict(site="factory:1", room_surface=None)
    records = [base, factory, house, factory | dict(case="wind", home_surface=0.2)]
    row, standard = sensitivity.aggregate(records)
    assert row["case"] == "wind"
    assert row["loss"] == pytest.approx(0.15)
    assert row["minimum"] == 0.1 and row["refused"] == 2
    assert standard["loss"] == 0
    with pytest.raises(ValueError, match="Unmatched"):
        sensitivity.aggregate(records[:-1])


def test_contacts_and_overconfident_pictures_are_never_dropped(tmp_path):
    (tmp_path / "exit").write_text("0")
    (tmp_path / "outcome.json").write_text(json.dumps(dict(
        assumptions={"overrides": {}}, surface=0.1, coarse=0.2, close=0, time=1.0,
        contact=True, launch=0.5, landed=False)))
    tick = dict(i=0, time=1.0, flight="flying", minimum=0, reason="blocked", error=0.11, allowance=0.1)
    (tmp_path / "ticks.jsonl").write_text(json.dumps(tick))
    row = sensitivity.observe(tmp_path, "factory:1", "real", "default", {})
    assert row["contact"] and row["minimum"] == 0 and row["wrong"] == row["sure"] == 1
    assert row["refused"] == 1


def test_only_calibration_may_be_removed_from_byte_comparison(tmp_path):
    import check_defaults
    old, new = tmp_path / "old", tmp_path / "new"
    for p in (old, new):
        p.mkdir()
        (p / "exit").write_text("0")
        for f in ("ticks.jsonl", "score-poses.json", "score-motion.json"):
            (p / f).write_bytes(b"evidence")
    record = dict(sha256=assumptions.settings()["sha256"], overrides={})
    (new / "outcome.json").write_text(json.dumps(dict(assumptions=record, x=1), sort_keys=True, separators=(",", ":")))
    (old / "outcome.json").write_text('{"x":1}')
    check_defaults.compare(old, new)
    (old / "outcome.json").write_text('{"x":2}')
    with pytest.raises(ValueError, match="Different outcomes"):
        check_defaults.compare(old, new)


def test_refused_ranch_has_zero_coverage_and_no_airborne_clearance(tmp_path):
    (tmp_path / "exit").write_text("0")
    out = dict(assumptions={"overrides": {}}, coarse=0, close=0, time=1, contact=False, landed=False)
    (tmp_path / "outcome.json").write_text(json.dumps(out))
    (tmp_path / "ticks.jsonl").write_text(json.dumps(dict(i=0, time=1, flight="grounded", minimum=0)))
    row = sensitivity.observe(tmp_path, "ranch:1", "real", "default", {})
    assert row["home_surface"] == 0
    assert row["minimum"] is None and not row["launched"]


def test_last_grounded_tick_retains_landing_contact(tmp_path):
    (tmp_path / "exit").write_text("0")
    out = dict(assumptions={"overrides": {}}, coarse=0, close=0, surface=0, time=1, launch=0.25,
               contact=True, landed=True)
    (tmp_path / "outcome.json").write_text(json.dumps(out))
    ticks = [dict(i=0, time=0.95, flight="landing", reason="explorer", minimum=0.002),
             dict(i=1, time=1, flight="grounded", reason="landed", minimum=0)]
    (tmp_path / "ticks.jsonl").write_text("\n".join(map(json.dumps, ticks)))
    row = sensitivity.observe(tmp_path, "ranch:1", "real", "default", {})
    assert row["minimum"] == 0 and row["first_zero"] == 1


def test_wind_summary_uses_only_flown_single_changes_and_keeps_counterexamples():
    def flight(wind, hit, launched=True, **extra):
        return dict(site="homes:1", arm="real", launched=launched, contact=hit,
                    assumptions=dict(overrides=dict(wind=wind, **extra)))
    records = [flight(0.05, True, brake=0.9), flight(0.1, False), flight(0.2, True),
               flight(0.15, False, False), flight(0.25, False)]
    assert sensitivity.wind_summary(records) == [
        dict(site="homes:1", arm="real", first=0.2, lower=0.1, higher_clear=[0.25])
    ]


def test_report_names_early_descent_and_keeps_cutoff_separate():
    data = dict(site="homes:4", arm="real", case="delay+50", launched=True, landed=True, seconds=45.4)
    assert "45.40 s, landed" in sensitivity.flight_label(data)
    assert "cutoff" in sensitivity.flight_label(data | dict(landed=False))
    assert "no launch" in sensitivity.flight_label(data | dict(landed=False, launched=False))


def test_historical_proof_selects_the_old_picture_path(tmp_path):
    import check_defaults
    options = sensitivity.treatments(True)["legacy-picture"]
    assert options == {"legacy_picture": 1}
    old, new = tmp_path / "then", tmp_path / "now"
    for path in (old, new):
        path.mkdir()
        (path / "exit").write_text("0")
        for name in ("ticks.jsonl", "score-poses.json", "score-motion.json"):
            (path / name).write_bytes(b"reference")
    record = dict(sha256=assumptions.settings()["sha256"], overrides=options)
    (old / "outcome.json").write_text('{"contact":false}')
    (new / "outcome.json").write_text(json.dumps(
        dict(air={"airborneSeconds": 2}, assumptions=record, contact=False),
        sort_keys=True, separators=(",", ":")))
    check_defaults.compare(old, new, legacy_picture=True)
    with pytest.raises(ValueError, match="Unexpected calibration"):
        check_defaults.compare(old, new)
