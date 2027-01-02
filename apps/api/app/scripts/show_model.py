"""Show the model an earlier build of a scan made, again.

    python -m app.scripts.show_model --build <job uuid>           # dry run: reads its files
    python -m app.scripts.show_model --build <job uuid> --apply   # shows it

For a rebuild that came out worse (`rebuild_scan`). The earlier build's levels become new
versions in the scan's place, and what the place shows of the scan's other builds, its detail
blocks too, leaves it. Nothing is deleted: naming the other build brings that one back,
without its blocks (`cut_models` makes them again). A dry run on the build shown now only
checks that its files can be read.

It takes and prints build ids, never upload ids: the workflow log is public.
"""

from __future__ import annotations

import argparse
import sys
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.base import utcnow
from app.models.scene import Element, SceneScan
from app.schemas import scene as s
from app.scripts.repaint_models import NEEDED_MB, available_mb, die_first
from app.services import blob_store, live_build
from app.services.errors import ConflictError
from app.services.place_transfer import MESH_CLASS, MESH_LAYER, mesh_level, preview_url
from app.services.scene_history import publisher, visible_elements

#: The last line of a run that finished, for a caller over SSH.
DONE = "SHOW-MODEL-OK"


def _whole(element_id: str) -> bool:
    return ":focus:" not in element_id


def _shown(db: Session, scan: SceneScan) -> dict[str, s.ElementRead]:
    """The scan's whole model as its place shows it now: levels and blocks."""
    now = utcnow()
    found = visible_elements(
        db, scan.scene_id, now, now, include_unregistered=True, layer=MESH_LAYER
    )
    return {
        e.id: e
        for e in found
        if mesh_level(e) and _whole(e.id) and publisher(e.id) == str(scan.sensor_id)
    }


def made_by(db: Session, scan: SceneScan, build: uuid.UUID) -> list[Element]:
    """The levels a build gave the scan's place, in their last version, coarse first."""
    rows = db.scalars(
        select(Element)
        .where(
            Element.scene_id == scan.scene_id,
            Element.id.startswith(f"real:{scan.sensor_id}:", autoescape=True),
            Element.data["class_name"].astext == MESH_CLASS,
            Element.data["evidence_refs"][2].astext == str(build),
        )
        .order_by(Element.version)
    )
    return [row for _, row in sorted({r.id: r for r in rows if _whole(r.id)}.items())]


def show(db: Session, build: uuid.UUID, *, apply: bool = False) -> list[str]:
    """What was done, or would be, a line each. Commits. Refuses with no upload id."""
    from app.api.v1.scenes import append, scene

    job = db.get(Job, build)
    scan = live_build.scan_of(db, job.capture_id) if job else None
    if scan is None or scan.sensor_id is None or scan.deleted_at:
        raise ConflictError("not the build of a scan")
    rows = made_by(db, scan, build)
    if not rows:
        raise ConflictError("this build gave its place no model")
    head = scene(db, scan.scene_id, lock=True) if apply else None
    shown = _shown(db, scan)
    now_shown = {e.evidence_refs[2] for e in shown.values() if len(e.evidence_refs) > 2}
    lines = []
    for row in rows:
        if (free := available_mb()) < NEEDED_MB:
            raise ConflictError(f"only {free} MB of memory free, {NEEDED_MB} needed")
        content = blob_store.read_in_pieces(db, scan.scene_id, row.version)
        if content is None or content[:4] != b"glTF":
            raise ConflictError(f"the file of {row.id} version {row.version} can't be read")
        line = f"{row.id} version {row.version}, {len(content) / 1e6:.1f} MB"
        current = shown.pop(row.id, None)
        element = s.ElementCreate.model_validate(row.data)
        # A scan moved since stands elsewhere: its old levels would show the room twice.
        if any(e.pose != element.pose for e in (current, *shown.values()) if e):
            raise ConflictError("the scan was moved since this build")
        if now_shown == {str(build)}:
            lines.append(f"{line}: shown now")
            continue
        if head is not None:
            element.url = preview_url(head.id, head.version + 1)
            revision = append(
                db,
                head,
                s.RevisionCreate(
                    op="upsert",
                    element=element,
                    expected_version=current.version if current else 0,
                ),
                utcnow(),
            )
            blob_store.add_model(db, head.id, revision.version, content)
            line += f" -> version {revision.version}"
        lines.append(line)
    if now_shown != {str(build)}:
        for left in shown.values():
            if head is not None:
                remove = s.RevisionCreate(op="remove", id=left.id, expected_version=left.version)
                append(db, head, remove, utcnow())
            lines.append(f"{left.id} version {left.version} leaves the place")
    db.commit()
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.show_model")
    parser.add_argument("--build", action="append", type=uuid.UUID, required=True)
    parser.add_argument("--apply", action="store_true", help="show the build's model")
    args = parser.parse_args(argv)
    from app.db import get_session_factory

    die_first()
    with get_session_factory()() as db:
        for build in dict.fromkeys(args.build):
            try:
                lines = show(db, build, apply=args.apply)
            except ConflictError as error:
                raise SystemExit(f"build {build}: {error}") from None
            sys.stdout.write("\n".join([f"build {build}:", *lines]) + "\n")
    if not args.apply:
        sys.stdout.write("dry run; nothing written\n")
    sys.stdout.write(DONE + "\n")


if __name__ == "__main__":
    main()
