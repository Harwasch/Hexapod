"""A private, restartable archive. Commit links only when every part is durable."""

import hashlib
import json
import tempfile
import zipfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from types import TracebackType
from typing import Any, BinaryIO, Self
from uuid import UUID, uuid4

from sqlalchemy import LargeBinary, and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, Job, ScanRequest, Site
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    AuditEvent,
    DeletionReceipt,
    Membership,
    Person,
)
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.privacy import Consent, DataExport
from app.models.scene import Element, PhotoPose, Revision, Scene, ScenePreview, SceneScan, Sensor
from app.services import (
    audit,
    browser_scan,
    draw,
    entitlements,
    full_delete,
    photo_poses,
    place_retention,
    privacy_records,
    scene_history,
)
from app.services.errors import ConflictError, NotFoundError
from app.storage import ObjectStorage

BLOCK = 256 * 1024
PART = 256 * 1024**2
LIFETIME = timedelta(days=7)


def encode(value: object) -> bytes:
    return json.dumps(value, default=str, ensure_ascii=False).encode()


def array(rows: Iterable[object]) -> Iterator[bytes]:
    yield b"["
    for i, row in enumerate(rows):
        if i:
            yield b","
        yield encode(row)
    yield b"]"


class Parts:
    """Bound both file data and ZIP central-directory memory. Each part stands alone."""

    def __init__(
        self, size: int, omitted: dict[str, Any], save: Callable[[UUID, Path], None]
    ) -> None:
        if size <= 0:
            raise ValueError("Invalid part size")
        self.size = size
        self.omitted = omitted
        self.save = save
        self.parts: list[UUID] = []
        self.files: list[dict[str, Any]] = []
        self.used = 0
        self.file: BinaryIO
        self.zip: zipfile.ZipFile

    def __enter__(self) -> Self:
        # An anonymous inode on the Linux worker disappears even on SIGKILL.
        self.file = tempfile.TemporaryFile()
        self.zip = zipfile.ZipFile(self.file, "w")
        return self

    def _finish(self) -> None:
        self.zip.writestr(
            "manifest.json",
            encode({"part": len(self.parts) + 1, "omitted": self.omitted, "files": self.files}),
        )
        self.zip.close()
        self.file.flush()
        key = uuid4()
        self.save(key, Path(f"/proc/self/fd/{self.file.fileno()}"))
        self.parts.append(key)

    def __exit__(
        self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        try:
            if kind is None:
                self._finish()
        finally:
            self.zip.close()
            self.file.close()

    def write(self, name: str, blocks: Iterable[bytes]) -> None:
        if any(part in ("", ".", "..") for part in name.split("/")) or any(
            c in name for c in ("\\", "\x00", ":")
        ):
            raise ValueError("Invalid archive name")
        source = iter(blocks)
        data = memoryview(next(source, b""))
        offset = 0
        while True:
            if self.used == self.size or len(self.files) >= 1024:
                self._finish()
                self.file.seek(0)
                self.file.truncate()
                self.zip = zipfile.ZipFile(self.file, "w")
                self.files = []
                self.used = 0
            target = name if not offset else f"{name}.part-{offset}"
            digest = hashlib.sha256()
            start = offset
            with self.zip.open(target, "w", force_zip64=True) as out:
                while data and self.used < self.size:
                    piece = data[: self.size - self.used]
                    out.write(piece)
                    digest.update(piece)
                    self.used += len(piece)
                    offset += len(piece)
                    data = (
                        data[len(piece) :]
                        if len(piece) < len(data)
                        else memoryview(next(source, b""))
                    )
            self.files.append(
                {
                    "source": name,
                    "path": target,
                    "offset": start,
                    "bytes": offset - start,
                    "sha256": digest.hexdigest(),
                }
            )
            if not data:
                return

    def object(self, store: ObjectStorage, key: str, name: str | None = None) -> None:
        with closing(store.open_object(key)) as body:
            self.write(name or key, iter(lambda: body.read(BLOCK), b""))


def prefix(job: DataExport) -> str:
    return f"exports/{job.person_id}/{job.id}/"


def home(db: Session, person: Person) -> Account:
    org = db.scalar(
        select(Account)
        .join(Membership)
        .where(
            Account.principal_id == person.principal_id,
            Account.kind == "personal",
            Account.id != FOUNDER_ACCOUNT_ID,
            Account.deleted_at.is_(None),
            Account.id == person.legacy_account_id,
            Membership.person_id == person.id,
            Membership.role == "owner",
        )
    )
    if not org or person.deleted_at:
        raise NotFoundError("export", "")
    return org


def request(db: Session, person: Person) -> None:
    org = home(db, person)
    previous = db.scalar(
        select(DataExport)
        .where(DataExport.person_id == person.id)
        .execution_options(populate_existing=True)
    )
    if previous:
        if previous.lease_until and previous.lease_until > utcnow():
            return
        if previous.account_id == org.id and (
            previous.state == "Preparing"
            or (
                previous.state == "Ready" and previous.expires_at and previous.expires_at > utcnow()
            )
        ):
            return
        if not claim_writer(db, previous.id):
            return
        previous.lease_until = None
        previous.account_id = org.id
        previous.state = "Preparing"
        previous.parts = []
        previous.created_at = utcnow()
        previous.expires_at = None
        row = previous
    else:
        row = DataExport(person_id=person.id, account_id=org.id)
        db.add(row)
        db.flush()
    audit.record(db, org.id, "export.requested", row.id)


def status(db: Session, person: UUID) -> dict[str, Any] | None:
    row = db.scalar(
        select(DataExport)
        .join(Account, Account.id == DataExport.account_id)
        .where(DataExport.person_id == person)
    )
    if not row or (row.expires_at and row.expires_at <= utcnow()):
        return None
    return {
        "state": row.state,
        "parts": row.parts,
        **({"expiresAt": row.expires_at} if row.expires_at else {}),
    }


def download(db: Session, person: UUID, part: UUID) -> str:
    job = db.scalar(
        select(DataExport).where(
            DataExport.person_id == person,
            DataExport.state == "Ready",
            DataExport.expires_at > utcnow(),
            DataExport.parts.contains([part]),
        )
    )
    if not job or home(db, db.get_one(Person, person)).id != job.account_id:
        raise NotFoundError("part", part)
    audit.record(db, job.account_id, "export.downloaded", job.id)
    key = prefix(job) + str(part) + ".zip"
    db.commit()
    return key


def omissions(db: Session, org: UUID) -> dict[str, Any]:
    places = select(Scene.deleted_at).where(Scene.owner_id == org, Scene.deleted_at.is_not(None))
    scans = (
        select(SceneScan.deleted_at)
        .join(Scene)
        .where(Scene.owner_id == org, SceneScan.deleted_at.is_not(None))
    )
    result: dict[str, Any] = {}
    dates = set()
    for label, query in (("places", places), ("scans", scans)):
        result[label] = 0
        for when in db.scalars(query):
            if when:
                result[label] += 1
                dates.add((when + place_retention.RETENTION).isoformat())
    result["restoreUntil"] = sorted(dates)
    # All split parts carry the same omission summary, including the first.
    shared = 0
    for sid in db.scalars(
        select(Scene.id).where(Scene.owner_id == org, Scene.deleted_at.is_(None))
    ):
        if not scene_history.hidden_publishers(db, sid):
            continue
        candidates = (
            select(Revision.element_id)
            .join(
                ScenePreview,
                (ScenePreview.scene_id == sid) & (ScenePreview.version == Revision.version),
            )
            .where(Revision.scene_id == sid, scene_history.visible_revision(db, sid))
        )
        shared += sum(
            1
            for ref in db.scalars(candidates.execution_options(yield_per=128))
            if ref and not scene_history.publisher(ref)
        )
    if shared:
        result["sharedModels"] = shared
        result["reason"] = "Shared models may include omitted scans."
    return result


def inline(db: Session, place: UUID, version: int, size: int) -> Iterator[bytes]:
    for start in range(1, size + 1, BLOCK):
        piece = func.substring(ScenePreview.content, start, BLOCK, type_=LargeBinary)
        yield db.execute(
            select(piece).where(ScenePreview.scene_id == place, ScenePreview.version == version)
        ).scalar_one()


def drawings(db: Session, store: ObjectStorage, writer: Parts, org: UUID, sid: UUID) -> None:
    rows = (
        select(DrawView)
        .join(Scene)
        .where(Scene.id == sid, Scene.owner_id == org, Scene.deleted_at.is_(None))
        .execution_options(yield_per=16, populate_existing=True)
    )
    hidden = scene_history.hidden_publishers(db, sid)
    for row in db.scalars(rows):
        sources = set(row.source_sensor_ids)
        if row.status == "done" and not sources:
            continue
        if camera := row.request.get("hidden_sensor_id"):
            sources.add(UUID(camera))
        sources.update(UUID(item["sensor_id"]) for item in row.skipped)
        visible = select(Sensor.id).where(
            Sensor.scene_id == sid,
            Sensor.id.in_(sources),
            ~Sensor.retired,
            Sensor.id.not_in(scene_history.deleted_sensors(db, sid)),
        )
        if sources != set(db.scalars(visible)) or hidden.intersection(map(str, sources)):
            continue
        writer.write(
            f"places/{sid}/draw/{row.id}/view.json",
            [
                encode(
                    {
                        "camera": row.camera,
                        "model": row.request.get("model"),
                        "status": row.status,
                        "createdAt": row.created_at,
                        "score": row.score,
                        "sources": row.source_sensor_ids,
                        "skipped": row.skipped,
                        "hiddenSensorId": row.request.get("hidden_sensor_id"),
                        "realPhotoOffsetMs": row.real_photo_offset_ms,
                    }
                )
            ],
        )
        if row.status == "done":
            writer.object(store, draw.key(row, "picture"))
            if row.real_photo_offset_ms is not None:
                writer.object(store, draw.key(row, "real-photo"))


def cameras(db: Session, writer: Parts, org: UUID, capture: UUID) -> None:
    # A build and a frame both reference a capture. Do not infer one link from the other.
    if not db.scalar(select(PhotoPose.job_id).where(PhotoPose.capture_id == capture).limit(1)):
        return
    try:
        scan, owner = photo_poses.source(db, capture)
    except ValueError:
        return
    if owner != org or not scan.sensor_id:
        return
    sensor = str(scan.sensor_id)
    if sensor in scene_history.hidden_publishers(db, scan.scene_id):
        return
    rows = (
        select(PhotoPose)
        .join(Job, Job.id == PhotoPose.job_id)
        .where(Job.capture_id == capture, PhotoPose.capture_id == capture)
        .order_by(PhotoPose.job_id, PhotoPose.frame_us)
        .execution_options(yield_per=64)
    )
    writer.write(
        f"captures/{capture}/photo-poses.json",
        array(
            {
                "jobId": p.job_id,
                "frameUs": p.frame_us,
                "frameIndex": p.frame_index,
                "deviceMs": p.device_ms,
                "elementId": p.element_id,
                "first": p.first,
                "status": p.status,
                "pose": p.pose,
                "lens": p.lens,
                "delta": p.delta,
            }
            for p in db.scalars(rows)
            if p.element_id is None or scene_history.publisher(p.element_id) == sensor
        ),
    )


def evidence(db: Session, store: ObjectStorage, writer: Parts, place: Scene) -> set[str]:
    sid = place.id
    hidden = scene_history.hidden_publishers(db, sid)
    sensors = select(Sensor).where(
        Sensor.scene_id == sid, Sensor.id.not_in(scene_history.deleted_sensors(db, sid))
    )
    writer.write(
        f"places/{sid}/sensors.json",
        array(
            {"id": s.id, "name": s.name, "kind": s.kind}
            for s in db.scalars(sensors)
            if str(s.id) not in hidden
        ),
    )
    previews = (
        select(
            Revision.version,
            Revision.element_id,
            ScenePreview.object_key,
            func.length(ScenePreview.content),
            Element.data,
        )
        .outerjoin(
            ScenePreview,
            (ScenePreview.scene_id == sid) & (ScenePreview.version == Revision.version),
        )
        .outerjoin(
            Element,
            (Element.scene_id == sid)
            & (Element.version == Revision.version)
            & (Element.id == Revision.element_id),
        )
        .where(Revision.scene_id == sid, scene_history.visible_revision(db, sid))
        .order_by(Revision.version)
    )
    for version, element, key, size, data in db.execute(previews.execution_options(yield_per=8)):
        if not element or (hidden and not scene_history.publisher(element)):
            continue
        if hidden and data and any(sensor in str(data) for sensor in hidden):
            continue
        name = f"places/{sid}/evidence/{version}"
        if data:
            writer.write(name + ".json", [encode(data)])
        if key:
            if not key.startswith(f"places/{sid}/previews/"):
                raise ConflictError("Unexpected preview location.")
            writer.object(store, key, name + ".glb")
        elif size:
            writer.write(
                name + (".jpg" if element.startswith("kf:") else ".bin"),
                inline(db, sid, version, size),
            )

    return hidden


def copy_tree(writer: Parts, store: ObjectStorage, root: str, *, public: bool = False) -> None:
    for key in full_delete._list(store, root):
        if not key.startswith(root) or key.endswith("/"):
            continue
        if root.startswith("runs/") and (key.endswith("/log.txt") or "/transfer/" in key):
            continue
        writer.object(store, key, ("published/" if public else "") + key)


def build(
    db: Session,
    person: Person,
    org: Account,
    writer: Parts,
    stores: Sequence[ObjectStorage],
    settings: Settings,
) -> None:
    from app.models.signin import SigninLink

    extra: dict[str, Any] = {}
    extra["staffRole"] = db.scalar(
        text("SELECT role FROM staff WHERE person_id=:id"), {"id": person.id}
    )
    extra["signIn"] = {
        "hosted": bool(
            db.scalar(
                select(SigninLink.hosted).where(
                    SigninLink.person_id == person.id, SigninLink.hosted, ~SigninLink.revoked
                )
            )
        )
    }
    extra["billing"] = {
        "plan": entitlements.plan_for(settings, org),
        "status": entitlements.status_at(entitlements.state(settings, org), utcnow()),
    }
    private = stores[0]
    writer.write(
        "profile.json",
        [
            encode(
                {
                    **extra,
                    "id": person.id,
                    "email": person.email,
                    "name": person.name,
                    "createdAt": person.created_at,
                    "ageMinimum": person.age_minimum,
                    "ageConfirmedAt": person.age_confirmed_at,
                }
            )
        ],
    )
    if person.photo_key and person.photo_key.startswith(f"people/{person.id}/"):
        writer.object(private, person.photo_key)
    choices = select(Consent).where(Consent.person_id == person.id).order_by(Consent.at)
    writer.write(
        "consents.json",
        array(
            {
                "document": c.document,
                "version": c.version,
                "at": c.at,
                "withdrawn": c.withdrawn_at,
                "surface": c.surface,
            }
            for c in db.scalars(choices.execution_options(yield_per=128))
        ),
    )
    hidden_target = or_(
        # Events can outlive both the object and its receipt.
        and_(
            AuditEvent.action.like("scan.%"),
            ~select(SceneScan.id)
            .join(Scene)
            .where(
                SceneScan.id == AuditEvent.target_id,
                SceneScan.deleted_at.is_(None),
                Scene.deleted_at.is_(None),
            )
            .exists(),
        ),
        and_(
            AuditEvent.action.like("place.%"),
            ~select(Scene.id)
            .where(
                Scene.id == AuditEvent.target_id,
                Scene.deleted_at.is_(None),
            )
            .exists(),
        ),
        AuditEvent.target_id.in_(select(Scene.id).where(Scene.deleted_at.is_not(None))),
        AuditEvent.target_id.in_(
            select(SceneScan.id)
            .join(Scene)
            .where(or_(SceneScan.deleted_at.is_not(None), Scene.deleted_at.is_not(None)))
        ),
        AuditEvent.target_id.in_(
            select(DeletionReceipt.subject_id).where(DeletionReceipt.subject.in_(("place", "scan")))
        ),
    )
    events = (
        select(AuditEvent, hidden_target)
        .where(AuditEvent.actor_id == person.id, AuditEvent.actor_kind == "person")
        .order_by(AuditEvent.id)
    )
    writer.write(
        "activity.json",
        array(
            {
                **({"at": e.at.date()} if hidden else {"at": e.at, "target": e.target_id}),
                "action": e.action,
                "organization": e.account_id,
                "ip": e.ip,
                "userAgent": e.user_agent,
            }
            for e, hidden in db.execute(events.execution_options(yield_per=128))
        ),
    )
    for request_row in db.scalars(
        select(ScanRequest).where(
            ScanRequest.requested_by == person.id, ScanRequest.owner_id == org.id
        )
    ):
        writer.write(
            f"scan-requests/{request_row.id}/request.json",
            [encode(privacy_records.details(db, [request_row], []))],
        )
        for video in privacy_records.videos(private, request_row):
            writer.object(private, video)
    blocked: set[UUID] = set()
    blocked_slugs: set[str] = set()
    bundles: set[UUID] = set()
    for place in db.scalars(select(Scene).where(Scene.owner_id == org.id)):
        if not place.deleted_at:
            writer.write(
                f"places/{place.id}/place.json",
                [encode({"name": place.name, "createdAt": place.created_at, "id": place.id})],
            )
            hidden = evidence(db, private, writer, place)
            drawings(db, private, writer, org.id, place.id)
            if hidden:
                blocked.update(
                    c.id
                    for c in db.scalars(
                        browser_scan.recordings_of(place.id).where(
                            Capture.metadata_["sensorId"].astext.in_(hidden)
                        )
                    )
                )
        else:
            blocked.update(c.id for c in db.scalars(browser_scan.recordings_of(place.id)))
        for scan in full_delete.place_scans(db, place.id):
            traces = full_delete.traces(db, scan)
            if (
                place.deleted_at
                or scan.deleted_at
                or any(
                    str(t.sensor_id) in scene_history.hidden_publishers(db, t.scene_id)
                    for t in traces
                )
            ):
                # Purge spares files still linked elsewhere. Export omits ambiguous inputs.
                if scan.capture_id:
                    blocked.add(scan.capture_id)
                blocked_slugs.update((f"hex-{scan.id}", f"live-{scan.id}"))
                continue
            writer.write(
                f"places/{place.id}/scans/{scan.id}.json",
                [
                    encode(
                        {
                            "id": scan.id,
                            "startedAt": scan.started_at,
                            "stoppedAt": scan.stopped_at,
                            "pose": scan.pose,
                            "latitude": scan.latitude,
                            "longitude": scan.longitude,
                            "sensors": [
                                t.sensor_id
                                for t in traces
                                if db.scalar(
                                    select(Scene.id).where(
                                        Scene.id == t.scene_id,
                                        Scene.owner_id == org.id,
                                        Scene.deleted_at.is_(None),
                                    )
                                )
                            ],
                        }
                    )
                ],
            )
            bundles.add(scan.id)
    for bundle in bundles:
        copy_tree(writer, private, f"captures/bundles/{bundle}/")
    for capture in db.scalars(select(Capture).where(Capture.owner_id == org.id)):
        if capture.id in blocked or capture.slug in blocked_slugs:
            continue
        writer.write(
            f"captures/{capture.id}/metadata.json",
            [
                encode(
                    {"name": capture.name, "kind": capture.kind, "capturedAt": capture.captured_at}
                )
            ],
        )
        cameras(db, writer, org.id, capture.id)
        copy_tree(writer, private, f"captures/{capture.id}/")
        for job in db.scalars(select(Job.id).where(Job.capture_id == capture.id)):
            for i, store in enumerate(stores):
                copy_tree(writer, store, f"runs/{job}/", public=bool(i))
    for site in db.scalars(select(Site).where(Site.owner_id == org.id)):
        writer.write(
            f"sites/{site.id}/site.json",
            [
                encode(
                    {
                        "name": site.name,
                        "boundary": json.loads(
                            db.execute(select(func.ST_AsGeoJSON(site.boundary))).scalar_one()
                        ),
                    }
                )
            ],
        )
        copy_tree(writer, stores[-1], f"sites/{site.id}/")


def claim_writer(db: Session, job_id: UUID) -> bool:
    # A live writer can exceed its lease. The connection releases this fence on death.
    return bool(
        db.scalar(
            select(
                func.pg_try_advisory_xact_lock(func.hashtextextended("export:" + str(job_id), 0))
            )
        )
    )


def work(
    db: Session, settings: Settings, stores: Sequence[ObjectStorage], *, part_size: int = PART
) -> bool:
    """Commit a short claim, then stream without holding row locks. Retry expired leases."""
    if not settings.rights or not stores:
        return False
    db.info.setdefault("audit", {"actor_kind": "system"})
    # A live stream whose lease has elapsed must not hold up later requests.
    busy: list[UUID] = []
    while True:
        job = db.scalar(
            select(DataExport)
            .where(
                or_(DataExport.state == "Preparing", DataExport.expires_at <= utcnow()),
                or_(DataExport.lease_until.is_(None), DataExport.lease_until <= utcnow()),
                DataExport.id.not_in(busy),
            )
            .order_by(DataExport.created_at, DataExport.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if not job:
            return False
        job_id = job.id
        if not claim_writer(db, job_id):
            busy.append(job_id)
            db.rollback()
            continue
        break
    lease = utcnow() + timedelta(minutes=15)
    job.lease_until = lease
    db.commit()
    if not claim_writer(db, job_id):
        db.rollback()
        return False
    claimed = db.get(DataExport, job_id, populate_existing=True)
    if not claimed or claimed.lease_until != lease:
        db.rollback()
        return False
    private = stores[0]
    root = prefix(claimed)
    if full_delete._sweep(private, set(), {root}, multipart=True)[1]:
        raise ConflictError("Export cleanup incomplete.")
    if job.expires_at:
        audit.record(db, job.account_id, "export.expired", job.id)
        db.delete(job)
        db.commit()
        return True

    def save(part: UUID, path: Path) -> None:
        private.upload_file(
            root + str(part) + ".zip", path, "application/zip", cache_control="private, no-store"
        )

    try:
        with db.begin_nested():
            person = db.get_one(Person, job.person_id)
            org = home(db, person)
            if org.id != job.account_id:
                raise ConflictError("Organization changed.")
            with Parts(part_size, omissions(db, org.id), save) as writer:
                build(db, person, org, writer, stores, settings)
            # Membership, deletion or directory state can change during slow uploads.
            # Take the short publication lock only after the last object has landed.
            db.refresh(person, with_for_update=True)
            if home(db, person).id != job.account_id:
                raise ConflictError("Organization changed.")
            job.parts = writer.parts
            job.state = "Ready"
    except Exception:
        job.state = "Failed"
        job.parts = []
        if full_delete._sweep(private, set(), {root}, multipart=True)[1]:
            raise ConflictError("Export cleanup incomplete.") from None
    job.lease_until = None
    job.expires_at = utcnow() + LIFETIME
    audit.record(db, job.account_id, "export." + job.state.lower(), job.id)
    db.commit()
    return True
