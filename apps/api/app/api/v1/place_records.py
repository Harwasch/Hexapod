"""Owner deletion and restore, phone history, upload diffs and coarse-first reads."""

from collections.abc import Iterator
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import gate
from app.api.deps import DbSession, RequireWriteOrPhoneKey, RequireWriteToken, SettingsDep, Storage
from app.api.scene_access import viewer
from app.api.v1.captures import STORAGE_RESPONSES
from app.api.v1.scenes import SnapshotReader, describe, save, scene
from app.models.account import Account, Membership
from app.models.base import utcnow
from app.models.scene import SceneScan
from app.schemas import scene as s
from app.services import phone_history as phone_history_service
from app.services import place_lod, place_retention, stored_captures, tenant_scope, usage
from app.services.errors import NotFoundError
from app.services.phone_device import device_hash

router = APIRouter(prefix="/places", tags=["places"])
# The web viewer's spelling of the same owner actions and coarse-first reads.
scene_router = APIRouter(prefix="/scenes", tags=["scenes"])
operator = [RequireWriteToken]


def visit(db: Session, place_id: UUID, scan_id: UUID, *, lock: bool = True) -> SceneScan:
    row = db.get(SceneScan, scan_id, with_for_update=lock)
    if row is None or row.scene_id != place_id:
        raise NotFoundError("scan", scan_id)
    return row


def named_owners(request: Request, db: Session) -> set[UUID]:
    """Additional memberships apply only to IDs offered by this installation."""
    caller = gate.caller_of(request)
    if not caller.person_id or "x-organization" in request.headers:
        return set()
    query = (
        select(Account.id)
        .join(Membership)
        .where(
            Membership.person_id == caller.person_id,
            Account.deleted_at.is_(None),
        )
    )
    if caller.signin_session is not None:
        query = query.where(
            func.signin_requirement(
                Account.id, Membership.role, caller.signin_method, caller.email
            ).is_(None)
        )
    return set(db.scalars(query))


def phone_sources(
    request: Request, db: Session, *, offered: bool
) -> Iterator[tuple[Session, set[UUID]]]:
    """Only the home scope lists by installation. Other scopes match offered IDs."""
    if "tenant_scope" not in db.info:
        yield db, named_owners(request, db)
        return
    yield db, set()
    if not offered or not gate.caller_of(request).person_id or "x-organization" in request.headers:
        return

    settings = request.app.state.settings
    with Session(db.get_bind()) as identity:
        if settings.billing != "off":
            identity.scalar(select(func.set_config("teloverse.billing", settings.billing, True)))
        teams = named_owners(request, identity) - {gate.creator(request)}

    for team in teams:
        with Session(
            db.get_bind(), info={"tenant_person": db.info["tenant_person"], "billing": settings}
        ) as reader:
            tenant_scope.bind(reader, team, None)
            yield reader, {team}


@router.post("/phone/history", dependencies=[RequireWriteOrPhoneKey])
def phone_history(value: s.HistoryQuery, request: Request, db: DbSession) -> s.HistoryPage:
    """This installation's visits, newest first. Retry-safe. An offered legacy id
    is claimed for this installation on its first lookup (docs/live-protocol.md)."""
    phone = request.state.api_credential == "phone"
    device = device_hash(request)
    found = []
    offered = bool(value.scan_ids or value.capture_ids)
    for reader, named in phone_sources(request, db, offered=offered):
        found.extend(
            phone_history_service.rows(
                reader,
                device,
                value,
                phone=phone,
                owner=gate.creator(request),
                named=named,
            )
        )
    return phone_history_service.page(found, value.cursor)


@router.post("/phone/stored", dependencies=[RequireWriteOrPhoneKey], responses=STORAGE_RESPONSES)
def phone_stored(
    value: s.StoredQuery, request: Request, db: DbSession, storage: Storage
) -> s.StoredCaptures:
    """Which of these scans the phone may delete its raw files of: every byte is in
    storage now. A scan left out is not confirmed, and the phone keeps it."""
    phone = request.state.api_credential == "phone"
    device = device_hash(request)
    captures = []
    for reader, named in phone_sources(request, db, offered=bool(device and value.capture_ids)):
        captures.extend(
            stored_captures.confirmed(
                reader,
                storage,
                device,
                value.capture_ids,
                phone=phone,
                owner=gate.creator(request),
                named=named,
            )
        )
    return s.StoredCaptures(captures=captures)


@router.delete("/{place_id}", dependencies=operator, status_code=204)
def delete_place(place_id: UUID, db: DbSession) -> None:
    """Hide a place and its visits now. Restorable for seven days."""
    place_retention.delete_place(db, scene(db, place_id, lock=True))
    save(db)


@router.post("/{place_id}/restore", dependencies=operator)
def restore_place(place_id: UUID, db: DbSession, settings: SettingsDep) -> s.Deletion:
    place = scene(db, place_id, lock=True, deleted=True)
    if settings.billing != "off" and place.deleted_at:
        usage.admit_new_place(db, settings, place.owner_id)
    place_retention.restore_place(db, place)
    save(db)
    return s.Deletion(id=place_id, deleted_at=None)


@router.delete("/{place_id}/scans/{scan_id}", dependencies=operator, status_code=204)
def delete_scan(place_id: UUID, scan_id: UUID, db: DbSession) -> None:
    """Hide one visit and its keyframes, mesh chunks and tiles. Restorable for seven days."""
    scene(db, place_id, lock=True)
    row = visit(db, place_id, scan_id)
    if row.deleted_at:
        raise NotFoundError("scan", scan_id)
    place_retention.delete_scan(db, row)
    save(db)


@router.post("/{place_id}/scans/{scan_id}/restore", dependencies=operator)
def restore_scan(place_id: UUID, scan_id: UUID, db: DbSession) -> s.Deletion:
    place = scene(db, place_id, lock=True, deleted=True)
    place_retention.restore_scan(db, place, visit(db, place_id, scan_id))
    save(db)
    return s.Deletion(id=scan_id, deleted_at=None)


scene_router.post("/{place_id}/restore", dependencies=operator)(restore_place)
scene_router.delete("/{place_id}/scans/{scan_id}", dependencies=operator, status_code=204)(
    delete_scan
)
scene_router.post("/{place_id}/scans/{scan_id}/restore", dependencies=operator)(restore_scan)


@scene_router.get("/{scene_id}/lod", dependencies=viewer)
@router.get("/{scene_id}/lod", dependencies=viewer)
def lod(scene_id: UUID, db: SnapshotReader) -> s.LodManifest:
    """Whole-place mesh levels, coarse first, and the photo thumbnail size."""
    head = scene(db, scene_id)
    return place_lod.manifest(db, head.id, head.version, utcnow())


@scene_router.get(
    "/{scene_id}/lod/mesh/{level}",
    dependencies=viewer,
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def lod_mesh(scene_id: UUID, level: int, db: SnapshotReader) -> Response:
    head = scene(db, scene_id)
    if not 0 <= level < len(place_lod.LEVELS):
        raise NotFoundError("level", level)
    [(triangles, body)] = place_lod.levels(db, head.id, range(level, level + 1), utcnow())
    if not triangles:
        raise NotFoundError("level", level)
    return Response(
        body,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "private, no-store",
            "X-Triangles": str(triangles),
        },
    )


@scene_router.patch("/{scene_id}", dependencies=viewer)
@router.patch("/{scene_id}", dependencies=viewer)
def update_place(scene_id: UUID, value: s.PlaceUpdate, db: DbSession) -> s.SceneRead:
    place = scene(db, scene_id, lock=True)
    place.keep_improving = value.keep_improving
    if "tenant_scope" in db.info:
        result = describe(db, place)
        save(db)
        return result
    save(db)
    return describe(db, place)
