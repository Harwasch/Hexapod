"""Rigidly rebase scan-owned evidence. Shared observations stay with the place.

A scan's mesh levels (`layer: "real"`, `class: "mesh-lod"`, app/worker/mesh_publish.py)
are its own: their GLB stays in the capture frame and only the pose moves. Each new
revision gets its own copy of the GLB preview, copied inside the database, and a `url`
naming it, so a level always serves from the place and version it is read at.
"""

import base64
import gzip
import io
import itertools
import struct
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.scene import Element, Revision, Scene, ScenePreview
from app.models.scene_library import LibraryEntry
from app.schemas import scene as s
from app.schemas.scene_library import ObjectInstance
from app.services import blob_store
from app.services.errors import ConflictError
from app.services.relocalize import Array, apply, matrix, pose_of

if TYPE_CHECKING:
    from app.api.v1.scenes import Prefetched


def rebase_tile(blob: bytes, transform: Array) -> bytes:
    # Here, not at module level: scipy is ~0.16 s of every API and worker start.
    from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

    # T2 uses degree-zero SPZ v2. Leave opacity, colour and scale byte-exact.
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(blob)) as stream:
            raw = bytearray(stream.read(16 * 1024 * 1024 + 1))
        magic, version, n, degree, bits = struct.unpack_from("<4sIIBB", raw)
    except (struct.error, EOFError, OSError) as exc:
        raise ConflictError("Malformed tile") from exc
    if (
        (magic, version, degree) != (b"NGSP", 2, 0)
        or bits > 23
        or len(raw) != 16 + 19 * n
        or n == 0
    ):
        raise ConflictError("Unsupported tile")
    packed = np.frombuffer(raw, np.uint8, count=n * 9, offset=16).reshape(-1, 3, 3)
    fixed = packed @ [1, 256, 65536]
    fixed[fixed >= 1 << 23] -= 1 << 24
    moved = np.rint(apply(transform, fixed / (1 << bits)) * (1 << bits)).astype(np.int64)
    if (np.abs(moved) >= 1 << 23).any():
        raise ConflictError("Tile out of range")
    packed[:] = (moved[:, :, None] >> [0, 8, 16]) & 255
    rotations = np.frombuffer(raw, np.uint8, offset=16 + n * 16).reshape(-1, 3)
    xyz = rotations / 127.5 - 1
    q = Rotation.from_quat(np.column_stack((xyz, np.sqrt(np.maximum(0, 1 - (xyz**2).sum(1))))))
    rotated = (Rotation.from_matrix(transform[:3, :3]) * q).as_quat(canonical=True)
    rotations[:] = np.rint((rotated[:, :3] + 1) * 127.5).astype(np.uint8)
    return gzip.compress(raw, mtime=0, compresslevel=2)


MESH_LAYER = "real"
MESH_CLASS = "mesh-lod"
#: The same model cut into detail blocks, in one file read by byte range
#: (tools/pipeline/block_pack.py). Beside the levels, and moved, hidden and deleted with them.
BLOCKS_CLASS = "mesh-blocks"


def preview_url(scene_id: UUID, version: int) -> str:
    return f"/api/v1/scenes/{scene_id}/previews/{version}"


def mesh_level(item: s.ElementCreate | s.ElementRead) -> bool:
    return item.layer == MESH_LAYER and item.class_name in (MESH_CLASS, BLOCKS_CLASS)


def belongs(item: s.ElementRead, sensor: UUID) -> bool:
    refs = [ref for ref in item.evidence_refs if not ref.startswith(("library/", "change:"))]
    if item.layer == MESH_LAYER:
        return mesh_level(item) and item.id.startswith(f"real:{sensor}:")
    if item.layer == "mesh":
        return item.class_name == "chunk" and item.id.startswith(f"mesh:{sensor}:")
    if item.layer == "photo":
        refs = [item.id] if item.class_name == "keyframe" else refs
        return bool(refs) and all(ref.startswith(f"kf:{sensor}:") for ref in refs)
    return (
        (item.layer.startswith("library/") or item.layer == "tiles")
        and bool(refs)
        and all(ref.startswith(f"{sensor}:") for ref in refs)
    )


def overlaps(a: s.ElementCreate, b: s.ElementCreate) -> bool:
    return (
        a.class_name == b.class_name
        and a.layer == b.layer
        and all(a.bounds[i] < b.bounds[i + 3] and b.bounds[i] < a.bounds[i + 3] for i in range(3))
    )


def transfer_instance(
    db: Session, source: UUID, dest: UUID, item: s.ElementCreate, transform: Array | None
) -> None:
    _, _, v, key = item.evidence_refs[0].split("/")
    original = db.get(LibraryEntry, (source, "instances", key, int(v)))
    if not original:
        raise ConflictError("Missing instance evidence")
    instance = ObjectInstance.model_validate(original.data)
    name = instance.class_name
    class_entry = db.scalar(
        select(LibraryEntry)
        .where(
            LibraryEntry.scene_id == dest, LibraryEntry.kind == "classes", LibraryEntry.key == name
        )
        .order_by(LibraryEntry.version.desc())
        .limit(1)
    )
    if not class_entry:
        prior = db.get(LibraryEntry, (source, "classes", name, instance.class_version))
        if not prior:
            raise ConflictError("Missing object class")
        class_entry = LibraryEntry(
            scene_id=dest, kind="classes", key=name, version=1, data={**prior.data, "version": 1}
        )
        db.add(class_entry)
        db.flush()
    instance.class_version = class_entry.version
    key = item.id.removeprefix("library:")
    instance.id = UUID(key)
    previous = db.scalar(
        select(LibraryEntry.version)
        .where(
            LibraryEntry.scene_id == dest, LibraryEntry.kind == "instances", LibraryEntry.key == key
        )
        .order_by(LibraryEntry.version.desc())
        .limit(1)
    )
    instance.version = (previous or 0) + 1
    instance.bounds = item.bounds
    instance.pose = item.pose
    if transform is not None:
        for part in instance.parts:
            part.pose = pose_of(transform @ matrix(part.pose))
    for evidence, ref in zip(instance.evidence, item.evidence_refs[1:], strict=False):
        evidence.frame = ref
    db.add(
        LibraryEntry(
            scene_id=dest,
            kind="instances",
            key=key,
            version=instance.version,
            data=instance.model_dump(mode="json"),
        )
    )
    item.evidence_refs[0] = f"library/instances/{instance.version}/{key}"


def rebase(
    db: Session,
    source: UUID,
    dest: UUID,
    device: UUID,
    replacement: UUID,
    transform: Array | None,
    row: s.ElementRead,
    existing: list[s.ElementRead],
) -> s.RevisionCreate:
    item = s.ElementCreate.model_validate(
        row.model_dump(exclude={"created_at", "version", "superseded_at"})
    )
    # None means replay this revision exactly, including noncanonical quaternions
    # and the original compressed bytes of a quantised splat.
    if transform is not None:
        corners = apply(
            transform,
            np.array(list(itertools.product(*zip(item.bounds[:3], item.bounds[3:], strict=True)))),
        )
        item.bounds = [*corners.min(0), *corners.max(0)]
        for part in item.parts or []:
            part.pose = pose_of(transform @ matrix(part.pose))
        if item.class_name != "spz":
            item.pose = pose_of(transform @ matrix(item.pose))
    item.id = item.id.replace(str(device), str(replacement))
    item.evidence_refs = [ref.replace(str(device), str(replacement)) for ref in item.evidence_refs]
    blob = None
    if item.layer in ("photo", "mesh"):
        preview = db.get(ScenePreview, (source, row.version))
        if preview is None:
            raise ConflictError("Missing preview")
        content = blob_store.read(preview)
        if item.class_name == "spz" and transform is not None:
            content = rebase_tile(content, transform)
        blob = base64.b64encode(content).decode()
    elif mesh_level(item):
        # The GLB is copied by `append_rebased`, too large for a base64 preview.
        pass
    else:
        same = [other for other in existing if overlaps(item, other)]
        if len(same) > 1:
            raise ConflictError("Ambiguous object")
        if same:
            item.id = same[0].id
        elif any(other.id == item.id for other in existing):
            item.id = (
                f"library:{uuid4()}" if item.layer.startswith("library/") else f"tile:{uuid4()}"
            )
        if item.evidence_refs[0].startswith("library/instances/"):
            transfer_instance(db, source, dest, item, transform)
    return s.RevisionCreate(
        op="upsert",
        element=item,
        effective_at=row.created_at,
        expected_version=0 if blob else None,
        preview_base64=blob,
    )


def append_rebased(
    db: Session,
    source: UUID,
    dest: Scene,
    write: s.RevisionCreate,
    row: s.ElementRead,
    now: datetime,
    *,
    known: "Prefetched | None" = None,
) -> Revision:
    """Append a `rebase` write; a mesh level also gets its GLB at the new version."""
    from app.api.v1.scenes import append

    element = write.element
    if element is None or not mesh_level(element):
        return append(db, dest, write, now, known=known)
    element.url = preview_url(dest.id, dest.version + 1)
    revision = append(db, dest, write, now, known=known)
    original = db.get(ScenePreview, (source, row.version))
    if original is None:
        raise ConflictError("Missing mesh level")
    # An offloaded level is copied under the new place's prefix, never shared.
    blob_store.copy_preview(db, original, dest.id, revision.version)
    return revision


def without_visit(db: Session, place: UUID, device: UUID, row: s.ElementRead) -> s.RevisionCreate:
    """A later visit can refine an earlier wall or instance under the same key."""
    remove = s.RevisionCreate(op="remove", id=row.id, effective_at=row.created_at)
    if row.layer in ("photo", "mesh", MESH_LAYER):
        return remove
    history = (
        select(Revision)
        .where(
            Revision.scene_id == place,
            Revision.element_id == row.id,
            Revision.effective_at <= row.created_at,
            Revision.version != row.version,
        )
        .order_by(Revision.effective_at.desc(), Revision.version.desc())
    )
    for revision in db.scalars(history):
        if revision.op == "remove":
            break
        element = db.get(Element, (place, row.id, revision.version))
        if element is None:
            raise ConflictError("Missing object revision")
        prior = s.ElementRead(
            **element.data,
            version=element.version,
            created_at=element.created_at,
            superseded_at=None,
        )
        if belongs(prior, device):
            remove.effective_at = prior.created_at
            continue
        item = s.ElementCreate.model_validate(element.data)
        if item.evidence_refs and item.evidence_refs[0].startswith("library/instances/"):
            transfer_instance(db, place, place, item, np.eye(4))
        return s.RevisionCreate(op="upsert", element=item, effective_at=remove.effective_at)
    return remove
