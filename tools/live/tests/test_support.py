import base64
import gzip
import json
from pathlib import Path

import numpy as np
import pytest

from change.support import support
from change.tiles import Tiles
from protocol import Packet

OFFICE = Path.home() / ".cache/live-reality-tools/tmp/office/office.jsonl.gz"


def cell(content):
    """A bytea cell: Postgres hex text (\\x...) or {"$b64": ...}."""
    if isinstance(content, str):
        return bytes.fromhex(content.removeprefix("\\x"))
    return base64.b64decode(content["$b64"])


def quad(origin, a, b, steps=6, anchor=0):
    origin, a, b = (np.asarray(v, float) for v in (origin, a, b))
    grid = [
        origin + a * i / steps + b * j / steps for i in range(steps + 1) for j in range(steps + 1)
    ]
    index = []
    for i in range(steps):
        for j in range(steps):
            index += [
                (i * (steps + 1) + j),
                ((i + 1) * (steps + 1) + j),
                ((i + 1) * (steps + 1) + j + 1),
                (i * (steps + 1) + j),
                ((i + 1) * (steps + 1) + j + 1),
                (i * (steps + 1) + j + 1),
            ]
    return Packet("add", 0, tuple(np.ravel(grid)), anchor, 0xFFFFFF, tuple(index))


def names(tiles):
    return sorted(t.name for t in tiles)


def test_corner_scan_gets_its_two_walls_ceiling_and_an_inferred_floor():
    # Seen from inside: walls at z = 3 (facing -z) and x = 2 (facing -x), a
    # ceiling at 1.4 facing down, a desk top at 0.3 and the mesh's low point -1.2.
    corner = [
        quad((-1, -1.2, 3), (0, 2.6, 0), (3, 0, 0)),
        quad((2, -1.2, 0), (0, 0, 3), (0, 2.6, 0)),
        quad((-1, 1.4, 0), (3, 0, 0), (0, 0, 3)),
        quad((0, 0.3, 1), (0, 0, 0.6), (1, 0, 0)),
    ]
    tiles = support(corner)
    assert names(tiles) == ["ceiling", "floor", "wall", "wall"]
    floor = tiles[0]
    assert floor.key == "support:floor:inferred"
    assert floor.bounds[4] == pytest.approx(-1.2, abs=0.05)
    walls = sorted((t for t in tiles if t.name == "wall"), key=lambda t: t.bounds[0])
    # The z = 3 wall spans x from -1 to 2; the x = 2 wall spans z from 0 to 3.
    assert walls[0].bounds[[2, 5]] == pytest.approx([3 - 0.0125, 3 + 0.0125], abs=0.05)
    assert walls[1].bounds[[0, 3]] == pytest.approx([2 - 0.0125, 2 + 0.0125], abs=0.05)
    assert walls[0].bounds[[1, 4]] == pytest.approx([-1.2, 1.4], abs=0.05)
    # The change worker can build its room on them.
    assert Tiles(tiles).shell.bounds == pytest.approx([-1, 0, 2, 3], abs=0.1)


def test_a_scanned_floor_is_observed_and_nothing_comes_from_no_mesh():
    room = [
        quad((0, 0, 0), (0, 0, 4), (4, 0, 0)),
        quad((0, 2.5, 0), (4, 0, 0), (0, 0, 4)),
        quad((0, 0, 0), (4, 0, 0), (0, 2.5, 0)),
    ]
    tiles = support(room)
    assert tiles[0].key.startswith("support:floor:") and tiles[0].key != "support:floor:inferred"
    assert tiles[0].bounds[4] == pytest.approx(0, abs=0.03)
    assert support([]) == []


@pytest.mark.skipif(not OFFICE.exists(), reason="Needs the Office prod copy")
def test_office_prod_copy():
    last, chunks, previews = {}, {}, {}
    with gzip.open(OFFICE, "rt") as dump:
        lines = list(dump)
    for line in lines:
        d = json.loads(line)
        row = d.get("row")
        if not row:
            continue
        if d["table"] == "scene_versions" and row["element_id"]:
            if row["version"] > last.get(row["element_id"], (0, ""))[0]:
                last[row["element_id"]] = (row["version"], row["op"])
        elif d["table"] == "scene_elements" and row["data"]["layer"] == "mesh":
            chunks[row["id"]] = max(row["version"], chunks.get(row["id"], 0))
        elif d["table"] == "scene_previews":
            previews[row["version"]] = cell(row["content"])
    mesh = [Packet.decode(previews[v]) for k, v in chunks.items() if last.get(k) == (v, "upsert")]
    tiles = support(mesh)
    # One corner: the ceiling and two walls are fitted, the unseen floor inferred.
    assert names(tiles) == ["ceiling", "floor", "wall", "wall"]
    ceiling = next(t for t in tiles if t.name == "ceiling")
    assert 1.3 < ceiling.bounds[1] < 1.45
    Tiles(tiles)


def test_incomplete_or_invalid_scans_do_not_seed_an_observation_grid():
    floor = quad((0, 0, 0), (0, 0, 4), (4, 0, 0))
    wall = quad((0, 0, 0), (4, 0, 0), (0, 2, 0))
    assert support([wall]) == []  # no depth to the room
    assert support([quad((0, 0, 0), (0, 0, 0), (1, 0, 0))]) == []
    assert support([quad((0, 0, 0), (0, 0, 1e6), (1e6, 0, 0))]) == []
    assert support([quad((0, 0, 0), (0, 0, 100), (100, 0, 0))]) == []
    assert support([quad((0, 0, 0), (0, 0, 0.1), (0.1, 0, 0))]) == []
    assert support([Packet("pose", 0, (0,) * 7), floor]) == support([floor])
    broken = quad((0, 0, 0), (0, 0, 4), (4, 0, 0))
    broken.values = (float("nan"), *broken.values[1:])
    assert support([broken, floor]) == support([floor])


def test_exact_room_height_includes_a_measured_floor():
    floor = quad((0, 0, 0), (0, 0, 4), (4, 0, 0), steps=1)
    ceiling = quad((0, 1.8, 0), (4, 0, 0), (0, 0, 4), steps=1)
    assert support([floor, ceiling])[0].key == "support:floor:0"


def test_a_wall_reduced_to_two_triangles_keeps_its_full_span():
    floor = quad((0, 0, 0), (0, 0, 4), (4, 0, 0), steps=1)
    wall = quad((0, 0, 0), (4, 0, 0), (0, 2.5, 0), steps=1)
    tiles = support([wall, floor])
    assert names(tiles) == ["floor", "wall"]
    assert tiles[1].bounds[[0, 1, 3, 4]] == pytest.approx([0, 0, 4, 2.5])
