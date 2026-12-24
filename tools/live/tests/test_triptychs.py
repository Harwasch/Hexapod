import base64

import cv2
import numpy as np
import pytest

from agent import judge
from agent.geometry import Frame


def frame(i):
    return Frame(
        str(i),
        (0, 0, 0, 0, 0, 0, 1),
        (32, 32, 16, 16),
        np.full((32, 32, 3), 10 * i, np.uint8),
        np.full((32, 32), 1000, np.uint16),
    )


@pytest.mark.parametrize("parent", [False, True])
def test_worst_candidate_views_include_the_same_camera_before_and_after(monkeypatch, parent):
    # Deliberately give the baseline and candidate opposite worst-first rankings.
    current_error = [120, 20, 80, 40]
    proposed_error = [20, 100, 40, 80]
    old = [{"key": "parent"}] if parent else []
    new = [{"key": "proposal"}]
    monkeypatch.setattr(judge, "classical", lambda frames: ["photo"])
    monkeypatch.setattr(judge, "geometry", lambda objects: [objects[0]["key"]])
    rendered = []

    def fake_render(scene, camera):
        rendered.append((scene[0], camera.ref))
        errors = proposed_error if scene == ["proposal"] else current_error
        drift = int(rendered.count((scene[0], camera.ref)) == 2)
        return camera.image + errors[int(camera.ref)] + drift, camera.depth

    monkeypatch.setattr(judge, "render", fake_render)
    held = [frame(i) for i in range(4)]
    measured = []

    def distance(x, y):
        measured.append(float(np.mean(abs(x - y))))
        return measured[-1]

    result = judge.evaluate([frame(5)], held, old, new, distance)

    def panels(image):
        decoded = cv2.imdecode(np.frombuffer(base64.b64decode(image), np.uint8), cv2.IMREAD_COLOR)
        return decoded[16, 16::32, 0].tolist()

    assert [panels(image) for image in result["worst"]] == [
        [10, 30, 110],
        [30, 70, 110],
        [20, 100, 60],
    ]
    assert [panels(image) for image in result["baselineWorst"]] == [[0, 120], [20, 100], [30, 70]]
    reference = "parent" if parent else "photo"
    assert rendered == [
        (model, f.ref) for f in held for model in (reference, reference, "proposal")
    ]
    assert [row["ref"] for row in result["samples"]] == [f.ref for f in held]
    for i, row in enumerate(result["samples"]):
        assert row["repeat"]["lpips"] > row["before"]["lpips"]
        assert [row[k]["lpips"] for k in ("before", "repeat", "score")] == measured[
            3 * i : 3 * i + 3
        ]
    # The fourth camera still contributes to the aggregate, even though it isn't reviewed.
    assert result["score"]["lpips"] == pytest.approx(np.mean(proposed_error) / 255)
    assert result["before"]["lpips"] == pytest.approx(np.mean(current_error) / 255)
