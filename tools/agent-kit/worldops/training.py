"""Fetch only listed training cameras and keep signed links out of the workspace."""

import io
import json
import re
import struct
from collections.abc import Mapping
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import UUID

import numpy as np
from PIL import Image

from agent import held_split
from agent.camera import bounded, supported_depth
from agent.geometry import Frame
from agent.scan_assets import photo_catalog
from worldops.client import KitError, Place, Refused, Row, checked_url, success
from worldops.scene import unpack_model

HEADER = struct.Struct("<4sHH4f")


def training_only(row: Row) -> None:
    if (
        any(row.get(k, False) is not False for k in ("held", "heldOut", "held_out", "isHeldOut"))
        or row.get("training", True) is not True
        or row.get("split", "training") not in ("train", "training")
    ):
        raise KitError("Refusing a non-training frame")


def stored_digests(metadata: Mapping[str, str]) -> list[bytes]:
    values = []
    for field in (held_split.HEADER, "keyframeSha256", "sha256"):
        if field in metadata:
            digest = bytes.fromhex(metadata[field])
            if len(digest) != 32 or held_split.held(digest):
                raise KitError("Refusing held-out or invalid keyframe digest")
            values.append(digest)
    return values


def listing(api: Place) -> dict[str, Row]:
    allowed: dict[str, Row] = {}
    cursor = 0
    while True:
        page = api.call("list_frames", cursor=cursor, limit=50)
        for row in page["frames"]:
            training_only(row)
            stored_digests(row)
            ref = row["id"]
            if not isinstance(ref, str) or not ref or ref in allowed or len(allowed) >= 128:
                raise KitError("Invalid training list")
            allowed[ref] = row
        following = page["nextCursor"]
        if following is None:
            return allowed
        if not page["frames"] or type(following) is not int or following <= cursor:
            raise KitError("Invalid training cursor")
        cursor = following


def storage_path(url: str, place: UUID, pattern: str) -> str:
    path = urlsplit(checked_url(url)).path
    match = re.search(rf"/scenes/{place}/mcp/{pattern}\Z", path)
    if not match or ".." in path:
        raise KitError("Unexpected storage link")
    return match[1]


def keyframe(row: Row, jpeg: bytes, depth: bytes) -> bytes:
    w, h = row["depth"]["width"], row["depth"]["height"]
    if not (0 < w <= 160 and 0 < h <= 120 and len(depth) == w * h * 2):
        raise KitError("Invalid depth grid")
    return HEADER.pack(b"T2KF", w, h, *row["intrinsics"]["normalized"]) + depth + jpeg


def fetch(api: Place, place: UUID, folder: Path, index: int, listed: Row) -> Row:
    ref = listed["id"]
    row = api.call("get_frame", id=ref)
    training_only(row)
    if row["id"] != ref or row["pose"] != listed["pose"]:
        raise KitError("Training frame changed during pull")
    digests = stored_digests(listed) + stored_digests(row)
    image, depth = row["image"], row["depth"]
    training_only(image)
    training_only(depth)
    version = storage_path(image["url"], place, r"frames/([0-9]+)/image\.jpg")
    if storage_path(depth["url"], place, r"frames/([0-9]+)/depth\.u16") != version:
        raise KitError("Mismatched frame links")
    downloads = []
    for item in (image, depth):
        reply = api.http.get(item["url"])
        success(reply)
        digests.extend(stored_digests(reply.headers))
        if "sha256" in item and held_split.digest(reply.content).hex() != item["sha256"]:
            raise KitError("Asset digest mismatch")
        downloads.append(reply)
    jpeg, grid = (r.content for r in downloads)
    blob = keyframe(row, jpeg, grid)
    # The split uses stored T2KF bytes. A JPEG hash alone cannot establish it.
    if digests and set(digests) != {held_split.digest(blob)}:
        raise KitError("Keyframe digest mismatch")
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as photo:
        if photo.size != (image["width"], image["height"]):
            raise KitError("Invalid training photo dimensions")
    result = {key: row[key] for key in ("id", "pose", "intrinsics", "createdAt")}
    for kind, suffix, data in (("image", "jpg", jpeg), ("depth", "u16", grid)):
        name = f"{index:03}.{suffix}"
        (folder / name).write_bytes(data)
        result[kind] = {k: v for k, v in row[kind].items() if k in ("width", "height", "format")}
        result[kind]["file"] = name
    return result


def camera(folder: Path, row: Row) -> Frame:
    training_only(row)
    jpeg, grid = ((folder / row[k]["file"]).read_bytes() for k in ("image", "depth"))
    blob = bounded(keyframe(row, jpeg, grid))
    _, w, h, *k = HEADER.unpack_from(blob)
    depth = np.frombuffer(grid, "<u2").reshape(h, w)
    with Image.open(io.BytesIO(blob[HEADER.size + len(grid) :]), formats=["JPEG"]) as image:
        pixels = tuple(np.array(k) * [image.width, image.height, image.width, image.height])
        return Frame(
            row["id"],
            tuple(row["pose"]),
            pixels,
            np.asarray(image.convert("RGB")),
            supported_depth(depth),
        )


def photo_mesh(api: Place, place: UUID, folder: Path) -> Row | None:
    try:
        mesh = api.call("get_photo_mesh")
    except Refused as exc:
        if str(exc) == "not_found":
            return None
        raise
    level = mesh["level"]
    url = level.pop("url")
    storage_path(url, place, r"mesh/([0-9]+)\.glb")
    level["file"] = "photo.glb"
    with api.http.stream("GET", url) as response, (folder / "photo.glb").open("wb") as target:
        success(response)
        for chunk in response.iter_bytes():
            target.write(chunk)
    return {k: mesh[k] for k in ("level", "levels", "format")}


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def local_changes(previous: dict[str, str], incoming: dict[str, str]) -> bool:
    # Check the whole previous model, including deleted meshes and new name collisions.
    for name in previous.keys() | incoming.keys():
        if name != "scene.json" and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.(tri|atx)", name):
            raise KitError("Invalid model path in training index")
        path = Path(name)
        if path.is_symlink():
            return True
        if name in previous:
            if not path.is_file() or sha256(path) != previous[name]:
                return True
        elif path.exists():
            return True
    return False


def pull(api: Place, *, replace: bool = False) -> Row:
    summary = api.call("place_summary")
    place = UUID(summary["place"]["id"])
    if not summary["agentEnabled"]:
        raise KitError("agent_disabled")
    training = Path("training")
    if training.is_symlink():
        raise KitError("training must be a local directory")
    previous = training / "index.json"
    prior = json.loads(previous.read_bytes()) if previous.exists() else {}
    if prior and prior["place"] != str(place):
        raise KitError("Work folder belongs to a different place")
    allowed = listing(api)
    with TemporaryDirectory(dir=".", prefix=".worldops-") as scratch:
        stage = Path(scratch)
        folder = stage / "training"
        folder.mkdir()
        rows = [fetch(api, place, folder, i, row) for i, row in enumerate(allowed.values())]
        catalog, assets = photo_catalog([camera(folder, row) for row in rows])
        for name, data in assets.items():
            (folder / name).write_bytes(data)
        mesh = photo_mesh(api, place, folder)
        current = api.call("get_current_model", includeMeshes=True)
        model = stage / "model"
        model.mkdir()
        objects = unpack_model(model, current)
        incoming = {file.name: sha256(file) for file in model.iterdir()}
        hashes = prior.get("modelHashes", {})
        preserve = not replace and local_changes(hashes, incoming)
        destination = training / "current" if preserve else Path(".")
        if destination.is_symlink():
            raise KitError("Invalid model destination")
        edits = {
            o["key"]: {"offset": o.get("offset"), "hidden": o.get("hidden", False)}
            for o in current["objects"]
            if o.get("offset") or o.get("hidden")
        }
        # Keep comparing against the last model written to the work folder.
        manifest = dict(
            catalog,
            place=str(place),
            frames=rows,
            photoMesh=mesh,
            edits=edits,
            modelHashes=hashes if preserve else incoming,
        )
        (folder / "index.json").write_text(json.dumps(manifest, indent=2) + "\n")
        # Publish only after the entire list and all returned frames have passed.
        training.mkdir(exist_ok=True)
        destination.mkdir(exist_ok=True)
        for file in model.iterdir():
            file.replace(destination / file.name)
        for file in folder.iterdir():
            if file.name != "index.json":
                file.replace(training / file.name)
        (folder / "index.json").replace(previous)
    # Codex and Claude Code read these from the work folder by themselves.
    for name in ("AGENTS.md", "CLAUDE.md"):
        guide, target = Path(__file__).with_name(name), Path(name)
        if not guide.is_file():
            guide = Path(__file__).parents[1] / name  # A source checkout, not the wheel.
        if not (target.exists() or target.is_symlink()):
            target.write_bytes(guide.read_bytes())
    return {
        "preservedLocal": preserve,
        "model": (destination / "scene.json").as_posix(),
        "training": len(rows),
        "photoMesh": mesh is not None,
        "version": current["version"],
        "objects": len(objects),
    }
