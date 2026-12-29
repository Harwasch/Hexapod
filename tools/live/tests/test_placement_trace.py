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


async def test_worker_records_suppressed_repeats_without_changing_writes():
    from unittest.mock import AsyncMock, MagicMock

    from link import ms
    from register.worker import Placement

    worker = Placement()
    writer = MagicMock(request=AsyncMock(return_value=[]))
    roster = [{"id": "camera", "kind": "tapo"}]
    await worker.tick(writer, roster)
    for n in range(2):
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
