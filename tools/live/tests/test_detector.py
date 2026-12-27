import hashlib
from io import BytesIO
from unittest.mock import Mock

import numpy as np
import pytest

from movers import detector


@pytest.mark.parametrize("override", [None, "~/custom"])
def test_preloaded_nano_uses_per_user_or_configured_cache_offline(tmp_path, monkeypatch, override):
    monkeypatch.setenv("HOME", str(tmp_path))
    if override is None:
        monkeypatch.delenv("LIVE_PEOPLE_MODELS", raising=False)
        folder = tmp_path / ".cache/worldops/models"
    else:
        monkeypatch.setenv("LIVE_PEOPLE_MODELS", override)
        folder = tmp_path / "custom"
    body = b"verified fixture"
    spec = detector.Export("revision", hashlib.sha256(body).hexdigest(), len(body), 384)
    monkeypatch.setitem(detector.EXPORTS, "nano", spec)
    monkeypatch.setattr(
        detector, "urlopen", Mock(side_effect=AssertionError("unexpected download"))
    )

    folder.mkdir(parents=True)
    path = folder / "nano.onnx"
    path.write_bytes(body)
    assert detector.weights("nano") == path
    path.write_bytes(b"x" * len(body))
    with pytest.raises(ValueError, match="digest"):
        detector.weights("nano")


def test_only_verified_export_can_be_loaded(tmp_path, monkeypatch):
    body = b"test"
    spec = detector.Export("revision", hashlib.sha256(body).hexdigest(), len(body), 384)
    monkeypatch.setitem(detector.EXPORTS, "nano", spec)
    fetch = Mock(side_effect=[BytesIO(b"fake"), BytesIO(body)])
    monkeypatch.setattr(detector, "urlopen", fetch)
    monkeypatch.setattr(detector.shutil, "disk_usage", lambda _: Mock(free=3 * 1024**3))
    with pytest.raises(KeyError):
        detector.weights("other", tmp_path)
    with pytest.raises(ValueError):
        detector.weights("nano", tmp_path)
    assert not list(tmp_path.iterdir())
    path = detector.weights("nano", tmp_path)
    assert path.read_bytes() == body
    assert "/resolve/revision/onnx/model.onnx" in fetch.call_args.args[0]
    path.write_bytes(b"fake")
    with pytest.raises(ValueError):
        detector.weights("nano", tmp_path)


def test_sparse_coco_and_screen_containment():
    boxes = np.array(
        [
            [0.5, 0.5, 0.5, 0.5],
            [0.5, 0.5, 0.2, 0.2],
            [0.2, 0.5, 0.25, 0.5],
            [0.2, 0.1, 0.1, 0.1],
            [0.7, 0.85, 0.3, 0.3],
            [0.5, 0.5, 0.2, 0.3],
        ]
    )
    logits = np.full((len(boxes), 91), -8.0)
    logits[np.arange(5), [72, 1, 1, 17, 18]] = np.arange(6, 1, -1)
    people = detector.decode(boxes, logits)
    assert [d.kind for d in people] == ["person", "pet", "pet"]
    assert people[0].bottom == 0.75


def test_accept_low_scoring_pet_only_when_it_wins_the_query():
    boxes = np.tile([0.5, 0.5, 0.2, 0.2], (3, 1))
    logits = np.full((3, 91), -8.0)
    logits[:, 17] = [-1.0, -2.0, -1.0]
    logits[2, 16] = 2.0
    assert [d.kind for d in detector.decode(boxes, logits)] == ["pet"]
