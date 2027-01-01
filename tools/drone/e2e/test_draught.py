import json
import subprocess

import batch
import compare
import draught
import losses
import pytest


@pytest.mark.parametrize("speed", [3, 6, 8, 12, 45])
def test_steady_wall_or_fixed_heading(speed):
    wall = {"speed": speed / 100, "start": 4.25}
    assert draught.parse(f"steady:{speed}", 4.25) == wall
    assert draught.parse(f"steady:{speed}@wall", 4.25) == wall
    assert draught.parse(f"steady:{speed}@-90", 4.25) == dict(wall, degrees=-90)


def test_single_gust_and_sway():
    assert draught.parse("gust:25:3@8") == {"speed": 0.25, "gust": 3, "start": 8}
    assert draught.parse("sway:12:7", 3, "180") == {
        "speed": 0.12,
        "period": 7,
        "start": 3,
        "degrees": 180,
    }


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "steady",
        "gust:45:2",
        "gust:25:0@1",
        "gust:3:2@-1",
        "gust:3:2@nan",
        "steady:0",
        "steady:45.01",
        "steady:3@inf",
        "steady:12@361",
        "sway:6:0",
        "sway:1:NaN",
        "sway:3:0.01",
        "steady:3@wall@0",
        "steady:" + "9" * 400,
    ],
)
def test_hostile_draught_is_refused(bad):
    with pytest.raises(ValueError):
        draught.parse(bad)


def test_ambiguous_schedule_and_scripted_paths_are_refused(tmp_path):
    with pytest.raises(ValueError):
        draught.parse("gust:25:3@6", 4)
    with pytest.raises(ValueError):
        draught.parse("steady:6@wall", None, "90")
    with pytest.raises(ValueError):
        draught.parse(None, 3)
    with pytest.raises(ValueError):
        batch.fly(tmp_path, "survey:1", 8, draught="steady:3")


def test_off_is_inert_and_draught_cannot_leak_or_change_on_resume(
    tmp_path, monkeypatch
):
    sent = []
    monkeypatch.setenv("SORTIE_DRAUGHT", "stale")

    def launch(cmd, **kwargs):
        sent.append(kwargs["env"].get("SORTIE_DRAUGHT"))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(batch.subprocess, "run", launch)
    for off in [None, "off"]:
        folder = batch.fly(tmp_path, "home:1", 25, draught=off)
        assert not (folder / "draught.json").exists()
    folder = batch.fly(tmp_path, "home:1", 25, draught="steady:3@wall")
    assert sent[:2] == [None, None]
    assert json.loads(sent[2]) == {"speed": 0.03, "start": 0}
    assert (folder / "draught.json").read_text() == sent[2]
    (folder / "outcome.json").write_text(
        '{"requestedSeconds":25,"readings":"realistic"}'
    )
    assert batch.fly(tmp_path, "home:1", 25, draught="steady:3") == folder
    for changed in [None, "steady:6", "steady:3@45"]:
        with pytest.raises(ValueError, match="different draught"):
            batch.fly(tmp_path, "home:1", 25, draught=changed)


def test_reviewed_residual_plant_keeps_the_real_receiver(tmp_path):
    for module, ref in [
        ("DroneKit", "be0738b54"),
        ("DroneSimulated", draught.SIMULATOR),
    ]:
        compare.sources(tmp_path, module, compare.revision(ref))
    path = tmp_path / "DroneSimulated/SimulatedDrone.swift"
    old = path.read_bytes()
    compare.aircraft(tmp_path)
    joined = path.read_bytes()
    assert b"readings.enqueue(" in joined and b"velocity += air.rate" in joined
    assert (
        old[
            old.index(b"  private func integrate(") : old.index(
                b"  private func deliver()"
            )
        ]
        in joined
    )
    with pytest.raises(ValueError, match="--simulator"):
        draught.check(compare.revision("f302b3e0a"))


def test_unasked_motion_uses_previous_controls_and_actual_touchdown(tmp_path):
    folder = tmp_path / "homes-1"
    folder.mkdir()
    (folder / "draught.json").write_text(json.dumps(draught.parse("steady:3")))
    trace = []
    for i, x in enumerate([0, 0.01, 0.02, 0.06, 0.07, 0.09]):
        trace.append(
            {
                "i": i,
                "time": i / 20,
                "flight": "grounded" if i in (0, 5) else "flying",
                "lock": True,
                "truth": [x, 0 if i in (0, 5) else 1, 0],
                "wish": [0, 0, 0],
                "sticks": {"right": 1 if i == 2 else 0, "forward": 0},
                "draught": [0.03 if i not in (0, 5) else 0, 0, 0],
                "movement": [
                    x - (trace[-1]["truth"][0] if trace else 0),
                    0 if i not in (1, 5) else (1 if i == 1 else -1),
                    0,
                ],
                "contact": i >= 4,
            }
        )
    path = folder / "ticks.jsonl"

    def save():
        path.write_text("".join(json.dumps(t) + "\n" for t in trace))

    save()
    text = losses.replay(tmp_path)
    assert "Largest unasked" in text and "| yes | 0.030 | 0.090 | 0.090 |" in text
    trace.pop()
    save()
    assert "| yes | 0.020 | 0.070 | — |" in losses.replay(tmp_path)
    trace[1]["movement"] = [0, 0, 0]
    save()
    with pytest.raises(ValueError):
        losses.replay(tmp_path)


def test_cli_selects_reviewed_simulator_only_for_active_draught(tmp_path, monkeypatch):
    seen = []

    def compile_pilot(out, refs, image, walls):
        seen.append(refs["S"])

    monkeypatch.setattr(batch, "compile_pilot", compile_pilot)
    monkeypatch.setattr(batch, "report", lambda *args: False)
    monkeypatch.setattr(batch, "fly", lambda *args, **kwargs: None)
    for option in [[], ["--draught", "off"], ["--draught", "gust:25:3@8"]]:
        monkeypatch.setattr(
            batch.sys, "argv", ["batch.py", str(tmp_path), "homes:7", *option]
        )
        with pytest.raises(SystemExit) as done:
            batch.main()
        assert done.value.code == 0
    assert seen == ["HEAD", "HEAD", draught.SIMULATOR]


def test_steering_uses_live_horizontal_sticks_and_first_applied_land(tmp_path):
    folder = tmp_path / "homes-7"
    folder.mkdir()
    (folder / "draught.json").write_text(json.dumps(draught.parse("gust:25:0.2@0.08")))
    trace = []
    for i in range(10):
        trace.append(
            {
                "i": i,
                "time": i / 20,
                "flight": "flying",
                "lock": True,
                "truth": [0, 1, 0],
                "movement": [0, 0, 0],
                "contact": False,
                "draught": [0.25 if 2 <= i <= 5 else 0, 0, 0],
                "sticks": {
                    "right": -0.1 if i in (1, 3, 6) else 0,
                    "forward": 0.1 if i == 5 else 0,
                    "up": 1,
                    "turn": 1,
                },
                "wish": [1, 0, 0],
                "reason": "noWayHome",
                "action": "none",
            }
        )
    trace[4]["descent"] = {"latch": "blocked", "applied": True}
    trace[7].update(action="land", descent={"applied": False})
    trace[8].update(action="forceLand", reason="stale", descent={"applied": True})
    trace[9].update(action="land", reason="battery", flight="landing")

    def report():
        (folder / "ticks.jsonl").write_text(
            "".join(json.dumps(t) + "\n" for t in trace)
        )
        lines = losses.replay(tmp_path).splitlines()
        return next(line for line in lines if "(homes-7/ticks.jsonl)" in line)

    assert "| 2/4 (50.0%) | 0.32 | stale |" in report()
    trace[8].update(action="none")
    assert "| 2/4 (50.0%) | — | — |" in report()
    trace[4].update(action="land", reason="blocked")
    assert "| 2/4 (50.0%) | 0.12 | blocked |" in report()
    trace[3]["sticks"]["right"] = trace[5]["sticks"]["forward"] = 0
    assert "| 0/4 (0.0%) | 0.12 | blocked |" in report()
    del trace[2:]
    assert report().endswith("| — | — | — | same |")
