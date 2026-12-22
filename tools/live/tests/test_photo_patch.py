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
