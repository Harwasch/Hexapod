"""One place -> its physics scene, as a program the API's worker runs in a process of its own.

    python -m worldops_sim.place place.npz scene.json

`place.npz` holds the place as the scan and the modeling agent left it (Y up, metres):

- `shell_v`, `shell_f`: the scanned mesh, when no modelled building replaces it;
- `objects`: a JSON list of {id, movable, class, material, shell}, and for the k-th object
  `o<k>_v`, `o<k>_f` (its mesh as built) and `o<k>_b` (its boxes, 8 corners each). One with a
  `built` entry is unchanged since the last scene and comes with its finished solids instead.

`scene.json` is the manifest `scene.build_scene` writes. An object that is part of the building
stays an object here, one that never moves, so a wall the person hides in the Simulator is gone
for the robot too.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from worldops_sim.scene import SceneObject, build_scene, from_y_up


def convert(source: Path) -> str:
    with np.load(source, allow_pickle=False) as data:
        objects = [
            o["built"]
            if o.get("built")
            else SceneObject(
                id=str(o["id"]),
                vertices=from_y_up(data[f"o{k}_v"]),
                faces=data[f"o{k}_f"],
                movable=bool(o["movable"]),
                cls=o["class"],
                material=o["material"],
                shell=bool(o["shell"]),
                boxes=[from_y_up(b) for b in data[f"o{k}_b"]],
            )
            for k, o in enumerate(json.loads(str(data["objects"])))
        ]
        bundle = build_scene(from_y_up(data["shell_v"]), data["shell_f"], objects)
    return bundle.manifest_json()


if __name__ == "__main__":
    Path(sys.argv[2]).write_text(convert(Path(sys.argv[1])))
