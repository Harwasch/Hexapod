import json

import numpy as np

from register.automatic import locate, reference
from register.diagnostics import Trace
from sim.room import FIXED
from sim.tapo import baseline, camera_view, scan_frames


def test_recording_cannot_change_a_pose_or_a_rejection(capsys):
    scene = baseline()
    views = [v for f in scan_frames(scene) if (v := reference(f))]
    frame = camera_view(scene, np.array(FIXED[0]), 380, -0.08, False)
    for image in (frame, np.zeros_like(frame)):
        expected = locate(views, image, check_patches=True)
        with Trace(30) as trace:
            actual = locate(views, image, check_patches=True)
        assert json.dumps(expected).encode() == json.dumps(actual).encode()
        record = trace.payload(actual)
        assert record["decision"] == ("registered" if image.any() else "texture")
        if image.any():
            assert {"photo", "coarse", "refined", "patch", "final"} <= {
                s["gate"] for s in record["steps"]
            }
        assert len(json.dumps(record)) < 32768
        assert len(record["steps"]) <= 128
    assert capsys.readouterr() == ("", "")


async def test_worker_records_suppressed_repeats_without_changing_writes(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from link import ms
    from register.worker import Placement

    clock = [0.0]
    monkeypatch.setattr(asyncio.get_running_loop(), "time", lambda: clock[0])
    worker = Placement()
    writer = MagicMock(request=AsyncMock(return_value=[]), elements=AsyncMock(return_value=[]))
    roster = [{"id": "camera", "kind": "tapo"}]
    await worker.tick(writer, roster)
    for n in range(2):
        clock[0] = n * 60.0
        worker.offer("camera", np.zeros((180, 320), np.uint8), ms() + n)
        await worker.tick(writer, roster)
        if n == 0:
            roster[0]["calibration"] = dict(writer.request.call_args.args[1], version=1)
    assert sum(c.kwargs.get("method") == "PUT" for c in writer.request.call_args_list) == 1
    assert worker.attempts.qsize() == 2
    for _ in range(2):
        await worker.send_attempt(writer)
        path, body = writer.request.call_args.args
        assert path == "/sensors/camera/placement-attempts"
        assert body["decision"] == "scan"
        assert body["steps"][-1]["values"]["usable"] == 0
    writer.request.reset_mock()
    for sid in ("camera", "camera", "other"):
        worker.attempts.put_nowait((sid, {}))
        await worker.send_attempt(writer, 60)
    assert [c.args[0].split("/")[2] for c in writer.request.call_args_list] == ["other"]


def test_all_gate_names_and_measurements_fit_the_api_contract():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    contract = json.loads((root / "packages/contracts/openapi.json").read_text())
    step = contract["components"]["schemas"]["PlacementStep"]["properties"]
    gates = set(step["gate"]["enum"])
    metrics = set(step["values"]["propertyNames"]["enum"])
    for module in ("automatic", "worker", "adjust", "diagnostics"):
        tree = ast.parse((root / f"tools/live/register/{module}.py").read_text())
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                continue
            if call.func.id not in ("record", "record_support"):
                continue
            for node in ast.walk(call.args[0]):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    assert node.value in gates
            assert {k.arg for k in call.keywords if k.arg} <= metrics


def test_tapo_trace_explains_chance_and_independent_phone_agreement():
    from register.automatic import corroborated, lens, significant

    rng = np.random.default_rng(841)
    xy = rng.uniform([0, 0], [640, 360], (150, 2))
    xyz = rng.normal(size=(150, 3))
    mask = np.arange(150) < 40
    with Trace(30) as trace:
        assert significant(xyz, xy, mask, 640 * 360)
        assert not corroborated(
            np.arange(150) % 2,
            mask,
            np.zeros((2, 3)),
            lens(270, 270, (640, 360)),
            np.zeros(11),
            (640, 360),
        )
    assert trace.steps[0]["gate"] == "count"
    assert trace.steps[0]["values"]["success"] == 1
    assert trace.steps[0]["values"]["minimum"] == 16
    assert trace.steps[-1] == {
        "gate": "agreement",
        "values": {"groups": 2, "cm": 0, "minimum": 30, "success": 0},
    }


def test_noisy_search_keeps_final_rejection_within_limit():
    from register.diagnostics import record

    with Trace(30) as trace:
        record("scan", photos=12)
        for _ in range(60):
            record("coarse", success=0)
        for _ in range(64):
            record("refined")
        record("patchCount")
        record("patch")
        record("agreement", success=0)
        record("stale")
    assert len(trace.steps) == 128
    assert [step["gate"] for step in trace.steps[-2:]] == ["agreement", "stale"]


async def test_retrieval_records_full_search_ordinals_and_best_trials_under_pressure(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from register import worker
    from register.diagnostics import record

    place = worker.Placement()
    keys = [100 + 3 * i for i in reversed(range(92))]
    ranked = [keys[i] for i in (1, 55, 9, 19, 66, 3, 12, 4, 5, 8, 6, 23)]
    place.photos.rows = {key: {"evidenceRefs": ["phone"]} for key in keys}
    place.photos.index = dict.fromkeys(keys)
    monkeypatch.setattr(place.photos, "scan", AsyncMock())
    monkeypatch.setattr(
        place.photos, "view", AsyncMock(side_effect=lambda w, k, t: None if k == ranked[0] else k)
    )
    monkeypatch.setattr(worker, "shortlist", lambda index, image: ranked)

    def solve(refs, *args, **kwargs):
        assert refs == ranked[1:]
        for i in range(len(refs)):
            record("photo", view=i, matches=80 - i)
        for view in (0, 1, 2, -1):
            for i in range(14):
                record("coarse", view=view, fx=180 + i, success=1, inliers=40 - i)
        for _ in range(80):
            record("stability", cm=1)
        record("agreement", groups=1, success=0)
        return {"method": "T2/radial", "registration": "lost", "reason": "Uncertain patch geometry"}

    monkeypatch.setattr(worker, "locate", solve)
    burst = MagicMock(monochrome=False)
    burst.take.return_value = (np.zeros((360, 640), np.uint8), 30)
    place.latest["fixed"] = burst
    await place.tick(MagicMock(request=AsyncMock()), [{"id": "fixed", "kind": "tapo"}])
    _, attempt = place.attempts.get_nowait()
    steps = attempt["steps"]
    assert len(steps) <= 128 and len(json.dumps(attempt)) < 32768
    assert steps[0]["values"]["photos"] == 92
    selected = [s["values"] for s in steps if s["gate"] == "scan" and "iteration" in s["values"]]
    ordinals = [sorted(keys).index(k) for k in ranked]
    assert [v["view"] for v in selected] == ordinals
    assert [v["success"] for v in selected] == [0] + [1] * 11
    assert [
        (s["values"]["view"], s["values"]["matches"]) for s in steps if s["gate"] == "photo"
    ] == [(v, 80 - i) for i, v in enumerate(ordinals[1:])]
    assert {
        s["values"]["view"] for s in steps if s["gate"] == "coarse" and s["values"]["inliers"] == 40
    } == {*ordinals[1:4], -1}
    assert steps[-1]["gate"] == "agreement"
