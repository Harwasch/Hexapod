"""One file from a set of detail blocks, as a place stores and serves it.

`detail_blocks.py` writes a 3D Tiles set: `tileset.json` and one GLB per block. A place keeps
one object per model, so that moving, hiding and deleting a scan stay one step each. This puts
the set into that one object:

    "TVBK" · u32 version (1) · u32 index length · index (UTF-8 JSON) · the GLBs

The index is the set's own `tileset.json`, each `content.extras` also saying where its GLB
lies: `at: [offset, length]`, from the first byte after the index. The children of a block lie
side by side, because a viewer shows all of them or none: one ranged read brings them together.
Little endian. Read by `apps/web/src/scene/blocks/pack.ts`.
"""

from __future__ import annotations

import json
import shutil
import struct
import sys
from pathlib import Path
from typing import Any

MAGIC = b"TVBK"
VERSION = 1
SCHEMA = "blocks/1"


def pack(source: Path, target: Path) -> int:
    """Write the set in `source` to `target`. Returns how many blocks it holds."""
    document: dict[str, Any] = json.loads((source / "tileset.json").read_text())
    if document.get("asset", {}).get("extras", {}).get("schema") != SCHEMA:
        raise ValueError(f"{source.name} is not a {SCHEMA} set")
    files: list[Path] = []
    length = 0
    tiles = [document["root"]]
    for tile in tiles:  # grows as it goes: level by level
        name = tile["content"].pop("uri")
        if Path(name).name != name:
            raise ValueError(f"invalid block file {name!r}")
        path = source / name
        size = path.stat().st_size
        tile["content"].setdefault("extras", {})["at"] = [length, size]
        files.append(path)
        length += size
        tiles.extend(tile.get("children", []))
    index = json.dumps(document, separators=(",", ":")).encode()
    with target.open("wb") as out:
        out.write(MAGIC + struct.pack("<II", VERSION, len(index)) + index)
        for path in files:
            with path.open("rb") as body:
                shutil.copyfileobj(body, out)
    return len(files)


if __name__ == "__main__":
    sys.stdout.write(f"{pack(Path(sys.argv[1]), Path(sys.argv[2]))} blocks\n")
