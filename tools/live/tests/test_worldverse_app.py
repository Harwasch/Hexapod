"""Offline tests of the deployment definition and the CPU/GPU function boundaries."""

import hashlib
import runpy
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import modal
import numpy as np
import pytest

from draw import worldverse as wv

APP_FILE = Path(__file__).resolve().parents[3] / "infra/modal/worldverse.py"


def test_limits_and_pins(monkeypatch: pytest.MonkeyPatch) -> None:
    name = wv.APP + "-test-offline"
    monkeypatch.setenv("WORLDVERSE_APP", name)
    options = {}
    original = modal.App.cls

    def capture(app, **kwargs):
        options.update(kwargs)
        return original(app, **kwargs)

    monkeypatch.setattr(modal.App, "cls", capture)
    with (
        patch.object(modal.Volume, "from_name", wraps=modal.Volume.from_name) as volumes,
        patch.object(modal.Image, "env", autospec=True, side_effect=modal.Image.env) as env,
        patch.object(
            modal.Volume,
            "with_mount_options",
            autospec=True,
            side_effect=modal.Volume.with_mount_options,
        ) as mount,
    ):
        app = runpy.run_path(str(APP_FILE))
    assert env.call_args.args[1]["HF_HUB_OFFLINE"] == "1"
    mount.assert_called_once_with(app["volume"], read_only=True)
    assert app["app"].name == name
    assert options["min_containers"] == 0 and options["max_containers"] == 1
    assert options["gpu"] == "H200" and options["cpu"] == 4 and options["memory"] == 65536
    assert options["timeout"] == wv.TIMEOUT == 420 and options["scaledown_window"] == 10
    assert options["block_network"] is True and options["restrict_modal_access"] is True
    assert not options.get("secrets")
    volumes.assert_any_call(name + "-inbox", create_if_missing=True, version=2)
    assert set(options["volumes"]) == {"/weights", "/inbox"}
    assert options["volumes"]["/inbox"] is app["inbox"]
    assert wv.USD_PER_SECOND == pytest.approx(0.00158048)
    assert app["MODE"] == "ar" and app["REVISION"] == "706672f6e8392e015944ab6d7c3cac0cd4b240dc"
    assert app["RELEASES"]["bidirectional"][1] == "002f4b009ca345f7cd5fa907469f493af38ef7ec"
    assert app["COMMIT"] == "9cad57fe7b50224dd3bb84f38dc39879d438449b"
    pins = APP_FILE.with_name("worldverse-requirements.txt").read_text().splitlines()
    assert all("==" in line for line in pins if not line.startswith("#"))
    source = app["source"] / "worldverse"
    if source.is_dir():
        app["check_source"](source)


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> dict:
    # Replace only registration, so the actual function bodies run with offline doubles.
    def decorator(*args, **kwargs):
        return lambda f: f

    monkeypatch.setattr(modal.App, "function", decorator)
    monkeypatch.setattr(modal.App, "cls", decorator)
    monkeypatch.setattr(modal, "method", decorator)
    return runpy.run_path(str(APP_FILE))


def test_fill_rejects_corruption(
    worker: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fill = worker["fill"]
    volume = MagicMock()
    monkeypatch.setitem(fill.__globals__, "CHECKPOINT", tmp_path)
    monkeypatch.setitem(fill.__globals__, "volume", volume)
    hub, runtime = MagicMock(), MagicMock()
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setitem(sys.modules, "wv_runtime", runtime)
    data = b"{}"
    config = SimpleNamespace(
        rfilename="config.json",
        size=2,
        lfs=None,
        blob_id=hashlib.sha1(b"blob 2\0" + data, usedforsecurity=False).hexdigest(),
    )
    shard = SimpleNamespace(
        rfilename="weights.safetensors",
        size=2,
        lfs=SimpleNamespace(sha256=hashlib.sha256(data).hexdigest()),
    )
    hub.HfApi.return_value.model_info.return_value = SimpleNamespace(
        sha=worker["REVISION"], siblings=[config, shard]
    )
    hub.hf_hub_download.side_effect = lambda repo, name, **kwargs: tmp_path / name
    (tmp_path / config.rfilename).write_bytes(data)
    (tmp_path / "verified").write_text(worker["REVISION"])
    (tmp_path / shard.rfilename).write_bytes(b"!!")
    with pytest.raises(ValueError, match="digest"):
        fill()
    volume.commit.assert_not_called()
    assert not (tmp_path / "verified").exists()
    (tmp_path / shard.rfilename).write_bytes(data)
    assert fill() == worker["VERSION"]
    runtime.inspect_checkpoint.assert_called_once_with(tmp_path, {"mode": "ar"})
    volume.commit.assert_called_once()
    assert (tmp_path / "verified").read_text() == worker["REVISION"]
    for call in hub.hf_hub_download.call_args_list:
        assert call.kwargs["token"] is False and call.kwargs["revision"] == worker["REVISION"]


def test_refuse_bad_folder_or_open_network_before_reload(worker, monkeypatch):
    gpu = worker["WorldVerse"]()
    inbox = MagicMock()
    monkeypatch.setitem(gpu.draw.__globals__, "inbox", inbox)
    connect = MagicMock()
    monkeypatch.setattr(socket, "create_connection", connect)
    for bad in ["../outside", "a" * 31, "A" * 32, "g" * 32, "0" * 32 + "\n"]:
        with pytest.raises(ValueError):
            gpu.draw(bad)
    connect.assert_not_called()
    with pytest.raises(RuntimeError, match="network"):
        gpu.draw("a" * 32)
    connect.assert_called_once()
    inbox.reload.assert_not_called()


def test_pipeline_reuse_last_frame_and_cleanup(
    worker: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gpu = worker["WorldVerse"]()
    inbox = MagicMock()
    monkeypatch.setitem(gpu.draw.__globals__, "inbox", inbox)
    monkeypatch.setitem(gpu.draw.__globals__, "INBOX", tmp_path)
    connect = MagicMock(side_effect=OSError)
    monkeypatch.setattr(socket, "create_connection", connect)
    pipe, loader, exporter = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setitem(sys.modules, "torch", MagicMock())
    monkeypatch.setitem(sys.modules, "wv_runtime.data", loader)
    monkeypatch.setitem(sys.modules, "wv_runtime.utils.io", exporter)
    load = MagicMock(return_value=pipe)
    monkeypatch.setitem(gpu.draw.__globals__, "load_pipeline", load)
    n = wv.PATH_FRAMES
    loader.load_scene_inputs.return_value.target_poses = range(n)
    loader.scene_to_pipeline_kwargs.side_effect = lambda *args, **kw: {"num_frames": n}
    pipe.return_value = np.arange(n).reshape((1, n, 1, 1, 1))

    def save(frames, root):
        assert (root / "reference/000.png").read_bytes() == b"image"
        assert frames.shape == (1, 1, 1, 1) and frames.item() == n - 1
        path = root / "last.png"
        path.write_bytes(b"last")
        return [path]

    exporter.save_pngs.side_effect = save
    for i in range(2):
        folder = tmp_path / f"{i:032x}"
        (folder / "reference").mkdir(parents=True)
        (folder / "reference/000.png").write_bytes(b"image")
        seconds, version = gpu.draw(folder.name)
        assert (folder / "picture.png").read_bytes() == b"last"
        assert seconds >= 0 and version == worker["VERSION"]
        assert connect.call_count == inbox.reload.call_count == inbox.commit.call_count == i + 1
        assert not loader.load_scene_inputs.call_args.args[0].exists()
        pipe.assert_called_with(ar_first_chunk_size=n)
    load.assert_called_once()
    (folder / "picture.png").unlink()
    pipe.side_effect = ValueError("inference")
    with pytest.raises(ValueError, match="inference"):
        gpu.draw(folder.name)
    assert not loader.load_scene_inputs.call_args.args[0].exists()
    (folder / "reference/bad.png").touch()
    with pytest.raises(ValueError, match="Unexpected"):
        gpu.draw(folder.name)
    assert inbox.commit.call_count == 2
