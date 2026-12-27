"""Write the web physics test fixtures: the synthetic scanned room as a manifest, the MJCF this
converter makes from it, which the browser's toMjcf must match byte for byte, and the same room
as the modeling agent would leave it, every wall an object of its own.

    uv run python scripts/web_fixture.py ../../apps/web/src/scene/simulator/physics/fixtures
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parents[1] / "tests")]

import test_scene as t  # noqa: E402

from worldops_sim.scene import SceneObject, build_scene, to_mjcf  # noqa: E402


def main(out: Path) -> None:
    t.RNG = np.random.default_rng(3)
    shell = t.scanify(t.concat([t.box(e, a) for e, a in t.ROOM]), 0.004, 10)
    legs = [
        t.box((0.05, 0.05, 0.71), (sx * 0.65, sy * 0.4, 0.355)) for sx in (-1, 1) for sy in (-1, 1)
    ]
    table = t.concat([t.box((1.4, 0.9, 0.04), (0, 0, 0.73)), *legs])
    table.apply_translation((0.8, -1.4, 0))
    crate = t.box((0.4, 0.4, 0.4), (-1.5, 1.2, 0.201))
    objects = [
        SceneObject("table-1", table.vertices, table.faces, movable=True, cls="table"),
        SceneObject("crate-1", crate.vertices, crate.faces, movable=True, cls="crate"),
    ]
    bundle = build_scene(shell.vertices, shell.faces, objects)
    manifest = dict(bundle.manifest)
    manifest.pop("report", None)
    for o in manifest["objects"]:
        o["version"] = 1
    out.mkdir(parents=True, exist_ok=True)
    (out / "room.json").write_text(json.dumps(manifest, separators=(",", ":")))
    xml = to_mjcf(
        manifest,
        offsets={"crate-1": [0.5, 0.1, -0.2, 0, 0.3826834, 0, 0.9238795]},
        hidden={"table-1"},
    )
    (out / "room.mjcf.xml").write_text(xml)
    names = ("floor", "east", "west", "north", "south", "wall-a", "wall-b", "lintel")
    walls = [
        SceneObject(
            name,
            np.zeros((0, 3)),
            np.zeros((0, 3), np.int64),
            shell=True,
            boxes=[np.unique(t.box(ext, at, edge=10).vertices, axis=0)],
        )
        for name, (ext, at) in zip(names, t.ROOM, strict=True)
    ]
    legs = [
        t.box((0.05, 0.05, 0.71), (0.8 + sx * 0.65, -1.4 + sy * 0.4, 0.355), edge=10)
        for sx in (-1, 1)
        for sy in (-1, 1)
    ]
    table = t.concat([t.box((1.4, 0.9, 0.04), (0.8, -1.4, 0.73), edge=10), *legs])
    modelled = build_scene(
        np.zeros((0, 3)),
        np.zeros((0, 3), np.int64),
        [*walls, SceneObject("table", table.vertices, table.faces, cls="table")],
    ).manifest
    modelled.pop("report")
    for o in modelled["objects"]:
        o["version"] = 1
    (out / "modelled.json").write_text(json.dumps(modelled, separators=(",", ":")))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
