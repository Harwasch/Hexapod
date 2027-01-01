import json
import struct
from pathlib import Path
from typing import Any

import pytest

import block_pack


def tile(name: str, *children: dict[str, Any]) -> dict[str, Any]:
    return {"content": {"uri": f"{name}.glb", "extras": {"gpuBytes": 1}}, "children": [*children]}


def write(root: Path, tree: dict[str, Any], schema: str = "blocks/1") -> None:
    (root / "tileset.json").write_text(
        json.dumps({"asset": {"extras": {"schema": schema}}, "root": tree})
    )
    for name in ("r", "a", "b", "a0", "a1"):
        (root / f"{name}.glb").write_bytes(f"glTF-{name}".encode())


def test_each_block_is_where_the_index_says_and_siblings_lie_together(tmp_path: Path) -> None:
    write(tmp_path, tile("r", tile("a", tile("a0"), tile("a1")), tile("b")))
    assert block_pack.pack(tmp_path, tmp_path / "out.blocks") == 5
    data = (tmp_path / "out.blocks").read_bytes()
    magic, version, length = struct.unpack_from("<4sII", data)
    assert (magic, version) == (b"TVBK", 1)
    index, body = json.loads(data[12 : 12 + length]), data[12 + length :]
    found = []
    queue = [index["root"]]
    for node in queue:
        start, size = node["content"]["extras"]["at"]
        assert "uri" not in node["content"]
        found.append(body[start : start + size].decode())
        queue.extend(node["children"])
    assert found == ["glTF-r", "glTF-a", "glTF-b", "glTF-a0", "glTF-a1"]
    assert body.decode() == "".join(found)


def test_refuses_another_format_and_a_path_outside_the_set(tmp_path: Path) -> None:
    write(tmp_path, tile("r"), schema="blocks/2")
    with pytest.raises(ValueError, match="blocks/1"):
        block_pack.pack(tmp_path, tmp_path / "out")
    write(tmp_path, tile("../r"))
    with pytest.raises(ValueError, match="invalid block file"):
        block_pack.pack(tmp_path, tmp_path / "out")
