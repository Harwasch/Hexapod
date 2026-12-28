"""Keep scene.json editable. Only the wire representation contains mesh bytes."""

import base64
import json
import re
from pathlib import Path

from agent.validation import validate
from worldops.client import KitError, Row

FIELDS = {"key", "stage", "name", "parts", "meshFormat", "class", "movable", "material", "hinge"}


def unpack_model(folder: Path, current: Row) -> list[Row]:
    rows = []
    for obj in current["objects"]:
        key = obj["key"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
            raise KitError("Invalid model key")
        row = {k: v for k, v in obj.items() if k in FIELDS}
        if obj.get("meshBase64") is not None:
            name = key + (".atx" if obj["meshFormat"] == "photo-v1" else ".tri")
            (folder / name).write_bytes(base64.b64decode(obj["meshBase64"], validate=True))
            row.pop("parts", None)
            row["mesh"] = name
        elif obj.get("hasMesh"):
            raise KitError("Missing model mesh")
        rows.append(row)
    (folder / "scene.json").write_text(json.dumps(rows, indent=2) + "\n")
    return rows


def candidate() -> list[Row]:
    def read(name: str) -> bytes:
        path = Path(name)
        if (
            path.is_absolute()
            or not path.resolve().is_relative_to(Path.cwd())
            or not path.is_file()
        ):
            raise KitError("Mesh must be a file in the work folder")
        with path.open("rb") as mesh:
            return mesh.read(1_000_001)

    try:
        rows = json.loads(Path("scene.json").read_bytes())
        if not isinstance(rows, list) or not rows:
            raise KitError("scene.json needs 1–64 objects")
        for obj in rows:
            if not isinstance(obj, dict) or obj.keys() - FIELDS - {"mesh"}:
                raise KitError("Unknown object field. Use mesh paths for binary assets.")
            if ("parts" in obj) == ("mesh" in obj):
                raise KitError("Each object needs either parts or a mesh")
            if len(obj["name"]) > 160 or len(obj.get("class") or "") > 160:
                raise KitError("Names and classes are limited to 160 characters")
            for part in obj.get("parts", []):
                if set(part) != {"pose", "size", "color"}:
                    raise KitError("Each part needs pose, size and color")
                if any(type(v) not in (int, float) for v in part["pose"] + part["size"]):
                    raise KitError("Pose and size must be numeric")
        objects = validate(rows, read)
        json.dumps(objects, allow_nan=False)
        return objects
    except (KeyError, TypeError, ValueError, OSError, OverflowError, IndexError):
        raise KitError(
            "Invalid scene.json or mesh. Check keys, parts, hints and asset sizes."
        ) from None
