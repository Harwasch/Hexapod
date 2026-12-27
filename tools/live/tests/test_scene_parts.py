import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from agent.analysis_tools import validate
from agent.evidence import Window
from agent.geometry import Frame
from agent.rendering import geometry, render
from agent.runner import Job
from agent.workspace import Workspace


def camera(ref, color, depth=2000):
    image = np.empty((32, 32, 3), dtype=np.uint8)
    image[:] = color
    return Frame(
        ref, (0, 0, 0, 0, 0, 0, 1), (32, 32, 16, 16), image, np.full((16, 16), depth, np.uint16)
    )


async def test_builder_imports_only_training_pixels_and_depth(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_MODAL_APP", "unused")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    train = camera("train", [0, 128, 0])
    secret = camera("held", [255, 0, 255], 9000)
    room = MagicMock()
    # A legacy library item can have been colored from the same held view.
    prior = {
        "className": "chair",
        "id": "old",
        "pose": train.pose,
        "size": [1, 1, 1],
        "color": 0xFF00FF,
        "parts": [{"pose": train.pose, "size": [1, 1, 1], "color": 0xFF00FF}],
    }
    room.api = AsyncMock(return_value={"classes": [], "instances": [prior]})
    snapshot = {
        "scene": {"id": "place"},
        "elements": [{"layer": "photo", "class": "spz", "version": 999}],
        "events": [],
    }
    job = Job(
        room,
        snapshot,
        {"lease": {"id": "j", "region": "0,-1"}, "versions": [], "tasks": []},
        Window([train], [secret]),
    )
    monkeypatch.setattr(Workspace, "execute", AsyncMock(return_value="exit 0\n"))

    async def ask(role, prompt, mcp):
        from mcp.server.fastmcp.exceptions import ToolError

        library = (await mcp.call_tool("see", {"kind": "library"}))[1]
        assert "color" not in json.dumps(library)
        with pytest.raises(ToolError):
            await mcp.call_tool("import_scan", {"refs": ["held"]})
        for kind in ("photo", "splat"):
            await mcp.call_tool("import_scan", {"kind": kind, "key": kind})
        work = Workspace(tmp_path)
        model = validate(json.loads(work.read("scene.json")), work.read)
        assert {o["meshFormat"] for o in model} == {"photo-v1", "triangles-v1"}
        for surface in geometry(model)[1:]:
            assert np.max(abs(surface.vertices[:, 2] + 2)) < 0.2
            if surface.texture is not None:
                np.testing.assert_array_equal(surface.texture, train.image)
            else:
                assert np.all(surface.vertices[:, [3, 5]] == 0)
                assert np.all(surface.vertices[:, 4] == 128 / 255)
        await mcp.call_tool(
            "edit_scan",
            {"action": "extend", "key": "leg", "bounds": [0, 0, -1, 0.1, 1, -0.9], "color": 1},
        )
        assert json.loads(work.read("scene.json"))[-1]["key"] == "leg"
        assert [c.args[0] for c in room.api.await_args_list] == ["/agent/steps", "/library"]
        return "OK"

    job.models.ask = ask
    await job.run(tmp_path)


def test_cut_fill_replace_extend_and_sandbox_code(tmp_path, monkeypatch):
    from agent.scan_assets import prepare
    from agent.scene_parts import Scene

    monkeypatch.chdir(tmp_path)
    frame = camera("view", [10, 20, 30])
    frame.depth[7:9, 7:9] = 0
    folder = tmp_path / "training"
    folder.mkdir()
    prepare([frame], folder)
    scene = Scene([])
    scene.import_scan(folder=folder)
    scene.save()

    def read(name):
        return Path(name).read_bytes()

    def draw():
        return render(geometry(validate(scene.rows, read)), frame)

    assert draw()[1][16, 16] == 0
    scene.edit("fill", [-1, -1, -3, 1, 1, -1])
    scene.save()
    rgb, depth = draw()
    assert depth[16, 16] == 2000 and rgb[16, 16].tolist() == [10, 20, 30]
    scene.edit("cut", [-2, -2, -3, 0, 2, -1], key="chair", stage="big")
    scene.save()
    assert len(scene.rows) == 2
    assert scene.rows[1]["stage"] == "big"
    for a, b in zip((rgb, depth), draw(), strict=True):
        np.testing.assert_array_equal(a, b)
    scene = Scene.load()
    scene.edit("replace", [-2, -2, -2.1, 0, 2, -1.9], key="wall", color=0xFF0000, source="chair")
    scene.edit("extend", [0.2, 0, -1, 0.3, 1, -0.9], key="leg", color=12)
    scene.save()
    assert draw()[0][16, 5].tolist() == [255, 0, 0]
    assert len(scene.rows) == 3
    with pytest.raises(ValueError):
        scene.edit("cut", [-2, -2, -3, 0, 2, -1], key="../escape")


async def test_restart_materializes_binary_assets_and_publishes_format(tmp_path, monkeypatch):
    from agent.rendering import encode_photo
    from agent.runner import broadcast

    raw = encode_photo(camera("train", [22, 44, 55]))
    draft = validate(
        [
            {
                "key": "room",
                "stage": "shell",
                "name": "room",
                "mesh": "a.atx",
                "meshFormat": "photo-v1",
            }
        ],
        lambda _: raw,
    )
    work = Workspace(tmp_path)
    monkeypatch.setattr(work, "execute", AsyncMock(return_value="exit 0\n"))
    await work.start("", [], draft)
    assert "meshBase64" not in json.loads(work.read("scene.json"))[0]
    assert validate(json.loads(work.read("scene.json")), work.read) == draft
    assert list(json.loads(work.snapshot())) == ["notes.md"]
    assert "/training" not in work.command("true")
    room = MagicMock()
    publish = AsyncMock()
    room.rtc.local_participant.publish_data = publish
    at = "2026-12-22T00:00:00Z"
    rev = {
        "op": "upsert",
        "createdAt": at,
        "effectiveAt": at,
        "version": 1,
        "elementId": "agent:model:room",
    }
    await broadcast(room, {"revisions": [rev]}, draft, ["train"])
    assert json.loads(publish.await_args.args[0])["element"]["evidenceRefs"] == [
        "agent/photo-v1",
        "train",
    ]


def test_cut_crops_the_texture_on_grid_boundaries_without_changing_pixels(tmp_path):
    from agent.photo_patch import Patch
    from agent.scan_assets import prepare
    from agent.scene_parts import Scene

    frame = camera("view", [0, 0, 0])
    frame.image[:] = np.random.default_rng(317).integers(0, 256, frame.image.shape, dtype=np.uint8)
    prepare([frame], tmp_path)
    scene = Scene([])
    scene.import_scan(folder=tmp_path)
    before = render(geometry(validate(scene.rows, scene.data)), frame)
    scene.edit("cut", [-0.25, -0.25, -3, 0.25, 0.25, -1], key="inset")
    patch = Patch.unpack(scene.data("inset_0.atx"))
    assert patch.width < 32 and patch.height < 32
    after = render(geometry(validate(scene.rows, scene.data)), frame)
    for a, b in zip(before, after, strict=True):
        np.testing.assert_array_equal(a, b)


def test_training_catalog_is_byte_identical_when_held_pixels_change(tmp_path):
    from agent.scan_assets import prepare

    views = Window.split([camera(str(i), [i, 0, 255 - i], 1500 + i) for i in range(32)])
    assert len(views.held) > 1
    bundles = []
    for i, held in enumerate(views.held[:2]):
        split = Window.split([*views.training, held])
        assert split.held == [held]
        path = tmp_path / str(i)
        path.mkdir()
        prepare(split.training, path)
        bundles.append({p.name: p.read_bytes() for p in path.iterdir()})
    assert any(name.endswith(".atx") for name in bundles[0])
    assert any(name.endswith(".tri") for name in bundles[0])
    assert bundles[0] == bundles[1]


def test_large_catalog_and_local_splat_import_stay_within_caps(tmp_path):
    from agent.scan_assets import prepare
    from agent.scene_parts import Scene

    baseline = prepare([camera(str(i), [i, 30, 40]) for i in range(80)], tmp_path)
    scene = Scene([])
    report = scene.import_scan(folder=tmp_path)
    assert report["available"] == 80
    assert 1 < len(scene.rows) < 64
    assert report["added"][-1]["ref"] == "79"
    assert [obj["meshBase64"] for obj in baseline] == [
        obj["meshBase64"] for obj in validate(scene.rows, scene.data)
    ]
    scene.import_scan("splat", "detail", folder=tmp_path, bounds=[-1, -1, -3, 0, 1, -1])
    model = validate(scene.rows, scene.data)
    detail = geometry(model)[-1]
    assert np.all(detail.vertices[detail.faces, 0].mean(1) <= 0)
    scene.edit("erase", [-1, -1, -3, -0.5, 1, -1], source="detail")
    detail = geometry(validate(scene.rows, scene.data))[-1]
    assert np.all(detail.vertices[detail.faces, 0].mean(1) > -0.5)


def test_straight_wall_keeps_photo_detail(tmp_path):
    from agent.scan_assets import prepare
    from agent.scene_parts import Scene

    frame = camera("angled", [10, 20, 30])
    frame.image[8:18, 10:24] = [60, 120, 180]
    frame.depth[:, ::2] = 2030
    prepare([frame], tmp_path)
    scene = Scene([])
    scene.import_scan(folder=tmp_path)
    scene.edit("flatten", [-2, -2, -2.1, 2, 2, -1.9])
    surface = geometry(validate(scene.rows, scene.data))[-1]
    assert np.all(surface.vertices[:, 2] == -2)
    np.testing.assert_array_equal(surface.texture, frame.image)


def test_sandbox_helpers_need_only_the_mounted_files_and_stdlib(tmp_path):
    import subprocess

    from agent.scan_assets import prepare

    training = tmp_path / "inputs"
    training.mkdir()
    prepare([camera("training", [100, 20, 40])], training)
    job = tmp_path / "job"
    job.mkdir()
    work = Workspace(job)
    work.training = training
    command = work.command("true")
    assert command[command.index("/training") - 2 : command.index("/training")] == [
        "--ro-bind",
        str(training),
    ]
    helpers = tmp_path / "helpers"
    for file in ("agent/scene_parts.py", "agent/photo_patch.py"):
        pos = command.index("/helpers/" + file)
        assert command[pos - 2] == "--ro-bind"
        (helpers / file).parent.mkdir(parents=True, exist_ok=True)
        (helpers / file).write_bytes(Path(command[pos - 1]).read_bytes())
    # Exercise just our trusted helper sources with no host packages or job code.
    subprocess.run(
        [
            "/usr/bin/python3",
            "-S",
            "-c",
            """
from pathlib import Path
from agent.scene_parts import Scene
scene=Scene([])
scene.import_scan(folder=Path("../inputs"))
scene.save()
assert Scene.load().rows[0]["meshFormat"]=="photo-v1"
""",
        ],
        env={"PYTHONPATH": str(helpers)},
        cwd=job,
        check=True,
    )


def test_explicit_views_can_use_native_texture_when_window_is_reduced(tmp_path):
    from agent.photo_patch import Patch
    from agent.scan_assets import prepare
    from agent.scene_parts import Scene

    rng = np.random.default_rng(9)
    frames = []
    for i in range(6):
        frame = camera(str(i), [1, 2, 3])
        frame.image = rng.integers(0, 256, (400, 400, 3), dtype=np.uint8)
        frame.k = (400, 400, 200, 200)
        frames.append(frame)
    prepare(frames, tmp_path)
    scene = Scene([])
    report = scene.import_scan(folder=tmp_path)
    assert len(report["added"]) == 6
    assert all(r["size"] != r["original"] for r in report["added"])
    validate(scene.rows, scene.data)
    local = Scene([])
    report = local.import_scan(refs=["3"], folder=tmp_path)
    item = report["added"][0]
    assert item["mesh"] == local.rows[0]["mesh"]
    assert item["size"] == [400, 400]
    assert Patch.unpack(local.data(item["mesh"])).rgb == frames[3].image.tobytes()
