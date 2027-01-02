"""A second depth run for the photos that got little of it, on made-up depth maps."""

import subprocess
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from test_fill_depth import H, W, dmap

import fill_depth
import guess_fill
import model_scan
import more_partners
from contracts import StageContext
from recipe import load_recipe

SETTINGS = "Min Resolution = 640\nView Min Score = 2\nMin Angle = 3\nOptim Angle = 12\n"


def write(path: Path, share: float) -> None:
    depth = np.zeros((H, W), np.float32)
    depth[: round(H * share)] = 2.0
    fill_depth.write_dmap(path, dmap(depth))


def share(path: Path) -> float:
    return float((fill_depth.read_dmap(path).depth > 0).mean())


class Stub:
    attempt = 1

    def __init__(self, work: Path, *, settings: str = SETTINGS, fails: bool = False) -> None:
        self.work_dir, self.settings, self.fails = work, settings, fails
        self.commands: list[list[str]] = []
        self.lines: list[str] = []
        self.params: dict[str, Any] = {}

    def log(self, message: str) -> None:
        self.lines.append(message)

    def has_input(self, name: str) -> bool:
        return (self.work_dir / name).exists()

    def input(self, name: str) -> Path:
        return self.work_dir / name

    def param(self, name: str, default: Any = None) -> Any:
        return self.params.get(name, default)

    def run(self, argv: list[str]) -> None:
        self.commands.append(argv)
        if argv[0] == "ReconstructMesh":
            (self.work_dir / "surface.ply").write_text("surface")
        if argv[0] != "DensifyPointCloud":
            return
        if argv[1] == "none.mvs":
            (self.work_dir / more_partners.CONFIG).write_text(self.settings)
            raise subprocess.CalledProcessError(1, argv)
        if "--number-views" in argv and "--geometric-iters" not in argv:
            if self.fails:
                raise subprocess.CalledProcessError(139, argv)
            for number in range(3):
                path = self.work_dir / f"depth{number:04d}.dmap"
                if not path.exists() and number != 2:  # the last photo stays without
                    write(path, 0.6)


@pytest.fixture
def scene(tmp_path: Path) -> Path:
    for number, part in enumerate((0.5, 0.05, 0.1)):
        write(tmp_path / f"depth{number:04d}.dmap", part)
    return tmp_path


def again(stub: Stub) -> list[str]:
    return more_partners.again(cast(StageContext, stub), ["DensifyPointCloud", "scene.mvs"])


def test_only_photos_with_little_depth_get_looser_partners(scene: Path) -> None:
    good = (scene / "depth0000.dmap").read_bytes()
    stub = Stub(scene)
    extra = again(stub)
    assert stub.commands[-1] == ["DensifyPointCloud", "scene.mvs", *extra]
    assert extra[extra.index("--number-views") + 1] == "12"
    text = (scene / more_partners.CONFIG).read_text()
    assert "Min Angle = 0\n" in text and "View Min Score = 0.2\n" in text
    assert "Optim Angle = 12\n" in text and "Min Resolution = 640\n" in text
    assert (scene / "depth0000.dmap").read_bytes() == good
    assert share(scene / "depth0001.dmap") == pytest.approx(0.6, abs=0.02)
    # One the second run had nothing for keeps the little it had.
    assert share(scene / "depth0002.dmap") == pytest.approx(0.1, abs=0.02)


@pytest.mark.parametrize("stub", [{"fails": True}, {"settings": "Something Else = 1\n"}])
def test_a_failed_second_run_leaves_the_depth_there_was(scene: Path, stub: dict[str, Any]) -> None:
    before = {p.name: p.read_bytes() for p in more_partners.maps(scene)}
    assert again(Stub(scene, **stub)) == []
    assert {p.name: p.read_bytes() for p in more_partners.maps(scene)} == before


def test_photos_that_all_have_depth_cost_nothing(tmp_path: Path) -> None:
    write(tmp_path / "depth0000.dmap", 0.5)
    stub = Stub(tmp_path)
    assert again(stub) == [] and stub.commands == []


@pytest.mark.parametrize(("photos", "runs"), [(51, False), (50, True)])
def test_a_second_run_needs_two_photos_in_a_hundred(
    tmp_path: Path, photos: int, runs: bool
) -> None:
    for number in range(photos):
        write(tmp_path / f"depth{number:04d}.dmap", 0.05 if number == 1 else 0.5)
    before = (tmp_path / "depth0001.dmap").read_bytes()
    stub = Stub(tmp_path)
    assert bool(again(stub)) is runs
    assert bool(stub.commands) is runs
    assert ((tmp_path / "depth0001.dmap").read_bytes() != before) is runs


def test_the_fusing_run_follows_the_same_rule_without_any_lidar(scene: Path) -> None:
    stub = Stub(scene)
    stub.params = {"more_partners": True, "fill_lidar": True, "refine": False}
    model_scan.openmvs(cast(StageContext, stub))
    dense = [c for c in stub.commands if c[0] == "DensifyPointCloud" and c[1] != "none.mvs"]
    first, second, fuse = dense
    assert first[first.index("--fusion-mode") + 1] == "1" and "--number-views" not in first
    assert second[second.index("--fusion-mode") + 1] == "1"
    assert "--fusion-mode" not in fuse
    for command in second, fuse:
        assert command[command.index("--dense-config-file") + 1] == more_partners.CONFIG
        assert command.count("--max-threads") == 1


def test_the_guess_is_made_beside_the_depth_and_used_before_fusing(
    scene: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = Stub(scene)
    stub.params = {"fill_guess": True, "refine": False}
    monkeypatch.setattr(guess_fill.Guesser, "start", lambda _: stub.commands.append(["start"]))
    monkeypatch.setattr(guess_fill.Guesser, "fill", lambda *_, **__: stub.commands.append(["fill"]))
    model_scan.openmvs(cast(StageContext, stub))
    assert [c[0] for c in stub.commands] == [
        "colmap",
        "start",
        "InterfaceCOLMAP",
        "DensifyPointCloud",
        "fill",
        "DensifyPointCloud",
        "ReconstructMesh",
        "TextureMesh",
    ]


def test_every_new_step_is_off_in_the_recipe() -> None:
    stages = {stage.id: stage.params for stage in load_recipe("photo-mesh").stages}
    assert stages["pose"]["photo_cameras"] is False
    for switch in ("more_partners", "fill_guess", "even_paint"):
        assert stages["mesh"][switch] is False
