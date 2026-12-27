import base64
from dataclasses import replace

import numpy as np
import pytest

from agent.analysis_tools import validate
from agent.geometry import Frame
from agent.judge import evaluate
from agent.rendering import geometry, photo, render


def grid():
    image = np.random.default_rng(123).integers(0, 256, (48, 64, 3), dtype=np.uint8)
    depth = np.full((12, 16), 2000, np.uint16)
    depth[3:5, 4:6] = 0
    depth[:, 12:] = 3000
    return Frame("train", (1, 0, 0, 0, 0, 0, 1), (61, 61, 32, 24), image, depth)


def test_photo_matches_classical_geometry_pixels_and_scores():
    from agent.rendering import encode_photo

    frame = grid()
    raw = encode_photo(frame)
    item = {
        "key": "base",
        "stage": "shell",
        "name": "photo",
        "mesh": "base.atx",
        "meshFormat": "photo-v1",
    }
    model = validate([item], lambda _: raw)
    assert model == validate(model)
    assert model[0]["meshBase64"] == base64.b64encode(raw).decode()
    recovered = geometry(model)[-1]
    expected = photo(frame)
    for name in ("vertices", "faces", "texture"):
        np.testing.assert_array_equal(getattr(recovered, name), getattr(expected, name))
    assert model[0]["bounds"][5] == -2
    held = replace(frame, ref="held", pose=(1.1, 0, 0, 0, 0, 0, 1))
    a, b = render([expected], held), render(geometry(model), held)
    for original, decoded in zip(a, b, strict=True):
        np.testing.assert_array_equal(original, decoded)
    result = evaluate([frame], [held], [], model, lambda x, y: float(np.abs(x - y).mean()))
    assert result["score"] == result["before"]


def test_photo_validation_and_caps():
    from agent.rendering import encode_photo

    raw = encode_photo(grid())
    obj = {
        "key": "base",
        "stage": "shell",
        "name": "photo",
        "mesh": "base.atx",
        "meshFormat": "photo-v1",
    }
    for bad in [raw[:-1], raw + b"x", b"bad!" + raw[4:], raw[:4] + bytes(4) + raw[8:], bytes(48)]:
        with pytest.raises(ValueError):
            validate([obj], lambda _, value=bad: value)
    with pytest.raises(ValueError):
        validate([dict(obj, meshFormat="future")], lambda _: raw)
    with pytest.raises(ValueError, match="Oversized"):
        validate(
            [dict(obj, key=str(i), meshFormat="triangles-v1") for i in range(4)],
            lambda _: bytes(48 * 20000),
        )


def test_budgeted_import_matches_first_judge_and_replay_pixel_for_pixel(tmp_path, monkeypatch):
    from agent import judge, replay
    from agent.evidence import Window
    from agent.scan_assets import prepare
    from agent.scene_parts import Scene

    # A native asset fits alone, but six exceed the aggregate photo budget.
    # Overlap the cameras so this exercises draw order as well as texture resizing.
    rng = np.random.default_rng(20)
    frames = [
        Frame(
            str(i),
            (0.04 * i, 0, 0, 0, 0, 0, 1),
            (450, 450, 256, 192),
            rng.integers(0, 256, (384, 512, 3), dtype=np.uint8),
            np.full((60, 80), 2000, np.uint16),
        )
        for i in range(7)
    ]
    train, held = frames[:-1], frames[-1:]
    prepare(train, tmp_path)
    scene = Scene([])
    report = scene.import_scan(kind="photo", folder=tmp_path)
    assert all(row["size"] != row["original"] for row in report["added"])
    model = validate(scene.rows, scene.data)
    expected = render(geometry(model), held[0])
    assert not np.array_equal(expected[0], render([photo(f) for f in train], held[0])[0])

    renders = []

    def record(scene, frame):
        result = render(scene, frame)
        renders.append(result)
        return result

    def distance(x, y):
        return float(np.abs(x - y).mean())

    monkeypatch.setattr(judge, "render", record)
    monkeypatch.setattr(replay, "perceptual", lambda: distance)
    result = judge.evaluate(train, held, [], model, distance)
    scores = replay.compare(Window(train, held), [model])
    assert len(renders) == 6
    for rgb, depth in renders:
        np.testing.assert_array_equal(rgb, expected[0])
        np.testing.assert_array_equal(depth, expected[1])
    assert result["before"] == result["score"] == scores["classical"]
    (step,) = scores["versions"]
    assert step["metrics"] == scores["classical"] and not step["improved"]
    assert all(m["verdict"] == "within" and m["noise"] == 0 for m in step["comparison"].values())
