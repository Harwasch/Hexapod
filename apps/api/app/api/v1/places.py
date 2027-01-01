"""A phone grant is bound to a recording. Only the place frame goes on the wire."""

import base64
import io
import math
import struct
import time
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import numpy as np
from fastapi import APIRouter, Request, Response
from PIL import Image
from sqlalchemy import String, cast, func, select, union
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import gate
from app.api.deps import DbSession, LimitPairing, RequireWriteOrPhoneKey, SettingsDep
from app.api.scene_access import viewer
from app.api.v1.scenes import (
    append,
    founding,
    mint,
    operator,
    preview_pixels,
    save,
    scene,
    stop_scan,
    visible_preview,
)
from app.api.v1.scenes import (
    lock_scan as lock_scan,
)
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
from app.models.base import utcnow
from app.models.scene import Element, Revision, Scene, ScenePreview, SceneScan, Sensor
from app.schemas import place_scenes as ps
from app.schemas import scene as s
from app.services import (
    browser_pairing,
    browser_scan,
    consents,
    guest_scans,
    keyframes,
    live_wake,
    phone_access,
    place_graph,
    place_pairing,
    scan_build,
    usage,
)
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.phone_device import check_scan, device_hash
from app.services.place_transfer import append_rebased, belongs, rebase, without_visit
from app.services.relocalize import Array, Fit, View, apply, matrix, place_fit, pose_of, solve
from app.services.scene_history import deleted_sensors, visible_elements

place_router = APIRouter(prefix="/places", tags=["places"])
router = APIRouter(prefix="/scenes", tags=["scenes"])
phone_auth = [RequireWriteOrPhoneKey]
place_router.post("/phone/{scan_id}/stop", dependencies=phone_auth)(stop_scan)


def point(location: s.CoarseLocation) -> str:
    return f"SRID=4326;POINT({location.longitude:.4f} {location.latitude:.4f})"


#: The cover's slot in the keyframe variant cache, beside the longest-edge variants (>= 32).
COVER = -1


def thumbnail(patch: bytes, size: tuple[int, int] = (480, 320), turn: int = 0) -> bytes:
    """The keyframe's photo, small, turned `turn` degrees clockwise."""
    # The index only needs the JPEG tail, never a SIFT descriptor table.
    try:
        tag, w, h = struct.unpack_from("<4sHH", patch)
        if tag != b"T2KF" or w > 160 or h > 120:
            raise ValueError
        with Image.open(io.BytesIO(patch[24 + 2 * w * h :]), formats=["JPEG"]) as image:
            if max(image.size) > keyframes.MAX_EDGE:
                raise ValueError
            image.thumbnail(size)
            buffer = io.BytesIO()
            image.convert("RGB").rotate(-turn, expand=True).save(buffer, "JPEG", quality=84)
            return buffer.getvalue()
    except (struct.error, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidInputError("Invalid thumbnail") from exc


def read_view(pose: list[float], patch: bytes) -> View:
    try:
        return View.read(pose, patch)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidInputError("Invalid RGB-D keyframe") from exc


def observations(value: s.MatchScan | s.PlaceObservation) -> list[View]:
    try:
        return [
            read_view(f.pose, base64.b64decode(f.patch, validate=True)) for f in value.keyframes
        ]
    except ValueError as exc:
        raise InvalidInputError("Invalid RGB-D keyframe") from exc


def unregistered(db: Session, place: UUID) -> Any:
    """Publishers whose keyframes are not measured into the place frame, or are deleted.

    Approximate and hand-placed scenes are shown, but they never seed a match: a fit to
    them would inherit a GPS or hand guess as if it were measured.
    """
    guessed = select(SceneScan.sensor_id).where(
        SceneScan.scene_id == place,
        SceneScan.sensor_id.is_not(None),
        (SceneScan.result == "unregistered") | SceneScan.placement.in_(("approximate", "hand")),
    )
    return select(cast(union(deleted_sensors(db, place), guessed).subquery().c[0], String))


def current_keyframes(place: UUID) -> Any:
    return (
        select(Revision.version)
        .where(Revision.scene_id == place, Revision.element_id.like("kf:%"))
        .distinct(Revision.element_id)
        .order_by(Revision.element_id, Revision.effective_at.desc(), Revision.version.desc())
    )


def cover_version(db: Session, place: UUID) -> int | None:
    stmt = select(func.max(Element.version)).where(
        Element.scene_id == place,
        Element.version.in_(current_keyframes(place)),
        Element.data["class_name"].as_string() == "keyframe",
        func.split_part(Element.id, ":", 2).not_in(unregistered(db, place)),
    )
    return db.scalar(stmt)


def baseline(db: Session, place: UUID, sid: UUID | None = None) -> list[View]:
    # Read current revisions only. A moved keyframe's old bytes are still
    # addressable for replay but must never seed another match here.
    latest = (
        select(Revision.version)
        .where(Revision.scene_id == place, Revision.element_id.like("kf:%"))
        .distinct(Revision.element_id)
        .order_by(Revision.element_id, Revision.effective_at.desc(), Revision.version.desc())
    )
    stmt = (
        select(Element, ScenePreview.content)
        .join(
            ScenePreview,
            (ScenePreview.scene_id == Element.scene_id) & (ScenePreview.version == Element.version),
        )
        .where(
            Element.scene_id == place,
            Element.version.in_(latest),
            Element.data["class_name"].as_string() == "keyframe",
        )
    )
    if sid is None:
        # An unregistered visit's views sit in its own scan frame. Seeding a
        # match with them registered later revisits to the wrong origin.
        stmt = stmt.where(func.split_part(Element.id, ":", 2).not_in(unregistered(db, place)))
    if sid:
        if sid in db.scalars(deleted_sensors(db, place)):
            return []
        stmt = stmt.where(Element.id.startswith(f"kf:{sid}:"))
    views = []
    # Retain the founding sweep to constrain cumulative drift. Revisit
    # frames and later live views can extend the original field of view.
    founding = stmt.with_only_columns(Element.version).order_by(Element.version).limit(7)
    for row, blob in db.execute(
        stmt.order_by(Element.version.in_(founding).desc(), Element.version.desc()).limit(12)
    ):
        try:
            pose = row.data["pose"]
            views.append(
                read_view(pose, keyframes.cached((str(place), row.version), blob, row.id, pose))
            )
        except InvalidInputError:
            continue
    return views


def nearby(
    db: Session, source: Scene, simulated: bool, frames: list[View], scan: SceneScan
) -> list[tuple[Scene, Fit, list[View]]]:
    if source.centre is None or not frames:
        return []
    # A shared phone key must never become a path into operator rooms.
    eligible = select(Sensor.id).where(
        Sensor.scene_id == Scene.id,
        ~Sensor.retired,
        Sensor.simulated == simulated,
        Sensor.kind == "phone",
    )
    stmt = (
        select(Scene)
        .where(
            Scene.id != source.id,
            Scene.deleted_at.is_(None),
            Scene.phone_owned == source.phone_owned,
            Scene.owner_id == source.owner_id,
            func.ST_DWithin(Scene.centre, source.centre, 150),
            eligible.exists(),
        )
        .order_by(Scene.id)
    )
    candidates = []
    for target in db.scalars(stmt):
        refs = baseline(db, target.id)
        seed = scan.seed
        fit = solve(
            frames, refs, seed["pose"] if seed and seed["place"] == str(target.id) else None
        )
        if fit and fit.candidate:
            candidates.append((target, fit, refs))
    return sorted(candidates, key=lambda c: (c[1].automatic, c[1].stats["inliers"]), reverse=True)


def decisive(fits: list[Fit]) -> bool:
    """Merge without asking only on one strong fit with a clear lead."""
    if not fits or not fits[0].automatic or any(f.automatic for f in fits[1:]):
        return False
    rest = [fit.stats["inliers"] for fit in fits[1:]]
    return not rest or max(rest) < 0.8 * fits[0].stats["inliers"]


def coloured(view: View) -> tuple[Array, Array]:
    """The view's measured surface (its pose frame) with sRGB colours from its JPEG."""
    w, h = struct.unpack_from("<HH", view.patch, 4)
    depth = np.frombuffer(view.patch, "<u2", w * h, 24).reshape(h, w) * 0.001
    with Image.open(io.BytesIO(view.patch[24 + 2 * w * h :]), formats=["JPEG"]) as source:
        rgb = np.asarray(source.convert("RGB"))
    y, x = np.nonzero((depth >= 0.15) & (depth <= 10))
    u, v = (x + 0.5) / w, (y + 0.5) / h
    colours = rgb[(v * rgb.shape[0]).astype(int), (u * rgb.shape[1]).astype(int)]
    return view.surface, colours


def overlay(
    cover: View, views: list[View], refs: list[View], fit: Fit
) -> tuple[bytes, list[float]]:
    """The new scan drawn from the cover's camera, and the place in scan space.

    The JPEG has the thumbnail's exact size so the phone can draw it over the
    thumbnail at half opacity: if the fit is right the two pictures line up.
    Unobserved pixels stay black. The points (x, y, z triples in metres, the
    phone's own ARKit frame) let it draw the place live over its camera.
    """
    w, h, fx, fy, cx, cy = struct.unpack_from("<HH4f", cover.patch, 4)
    with Image.open(io.BytesIO(cover.patch[24 + 2 * w * h :]), formats=["JPEG"]) as source:
        frame = source.convert("RGB")
    frame.thumbnail((480, 320))
    width, height = frame.size
    pixels = np.zeros((height, width, 3), np.uint8)
    parts = [coloured(view) for view in views]
    points = apply(fit.transform, np.concatenate([p for p, _ in parts]))
    colours = np.concatenate([c for _, c in parts])
    camera = matrix(cover.pose)
    local = (points - camera[:3, 3]) @ camera[:3, :3]
    z = -local[:, 2]
    ahead = z > 0.15
    x = ((cx + fx * local[ahead, 0] / z[ahead]) * width).astype(int)
    y = ((cy - fy * local[ahead, 1] / z[ahead]) * height).astype(int)
    paint, depth = colours[ahead], z[ahead]
    order = np.argsort(-depth)  # far first, so nearer points win
    x, y, paint = x[order], y[order], paint[order]
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            inside = (x + dx >= 0) & (y + dy >= 0) & (x + dx < width) & (y + dy < height)
            pixels[y[inside] + dy, x[inside] + dx] = paint[inside]
    buffer = io.BytesIO()
    Image.fromarray(pixels).save(buffer, "JPEG", quality=80)
    surface = np.concatenate([r.surface for r in refs])
    rng = np.random.default_rng(0)
    if len(surface) > 1500:
        surface = surface[rng.choice(len(surface), 1500, replace=False)]
    scan_space = apply(np.linalg.inv(fit.transform), surface)
    return buffer.getvalue(), np.round(scan_space, 3).ravel().tolist()


def suggest(
    scan: SceneScan, target: Scene, fit: Fit, refs: list[View], views: list[View]
) -> s.Suggestion:
    picture, points = overlay(refs[0], views, refs, fit)
    return s.Suggestion(
        scene_id=target.id,
        thumbnail=base64.b64encode(thumbnail(refs[0].patch)).decode(),
        thumbnail_url=f"/api/v1/places/phone/{scan.id}/suggestion/thumbnail",
        overlay=base64.b64encode(picture).decode(),
        points=points,
        pose=pose_of(fit.transform),
        confidence=round(fit.confidence, 3),
        outcome="ask",
    )


def publish_views(
    db: Session, place: Scene, scan: SceneScan, views: list[View], now: datetime
) -> None:
    transform = matrix(scan.pose)
    for index, frame in enumerate(views):
        xyz = apply(transform, frame.surface)
        element = s.ElementCreate(
            id=f"kf:{scan.sensor_id}:start{index}",
            class_name="keyframe",
            layer="photo",
            pose=pose_of(transform @ matrix(frame.pose)),
            bounds=[*xyz.min(0), *xyz.max(0)],
            provenance="observed",
            evidence_refs=[str(scan.sensor_id), str(scan.id)],
        )
        append(
            db,
            place,
            s.RevisionCreate(
                op="upsert",
                element=element,
                expected_version=0,
                preview_base64=base64.b64encode(frame.patch).decode(),
            ),
            now,
        )


def grant_for(settings: SettingsDep, scan: SceneScan, device: Sensor) -> s.Grant:
    if device.retired or device.kind != "phone" or device.scene_id != scan.scene_id:
        raise ConflictError("Phone sensor unavailable")
    # Topics are not an authorization boundary. Even on a lost-reply retry,
    # workers must never see a pending visit as a place-space sensor.
    pending = scan.result == "pending"
    grant = mint(
        settings,
        scan.scene_id,
        "preview" if pending else "sensor",
        device.id,
        can_subscribe=not pending,
    )
    grant.pose, grant.result = scan.pose, scan.result
    # Safety net for a scan that starts long after the app's pre-wake: off the request
    # path, so a scan never waits on it (the phone's join retries while the room starts).
    live_wake.WAKER.nudge(settings)
    return grant


def decide(
    db: Session,
    settings: SettingsDep,
    source: Scene,
    scan: SceneScan,
    device: Sensor,
    value: s.MatchScan,
    *,
    defer: bool = False,
) -> s.Grant:
    views = observations(value)
    place_graph.remember_location(scan, value.location)
    if value.location:
        source.centre = point(value.location)
        db.flush()
        db.refresh(source)
    candidates = nearby(db, source, device.simulated, views, scan) if value.choice != "new" else []
    if defer:
        # New clients collect a short burst before publishing any coordinates.
        if candidates:
            first, seed, _ = candidates[0]
            scan.seed = {"place": str(first.id), "pose": pose_of(seed.transform)}
        return grant_for(settings, scan, device)
    if isinstance(value.choice, UUID) and (not candidates or value.choice != candidates[0][0].id):
        raise ConflictError("Candidate changed")
    now = utcnow()
    place = source
    if candidates:
        target, fit, refs = candidates[0]
        if value.choice is None and not decisive([f for _, f, _ in candidates]):
            # Remember the offered place for the thumbnail URL and the re-check.
            scan.seed = {"place": str(target.id), "pose": pose_of(fit.transform)}
            grant = grant_for(settings, scan, device)
            grant.suggestion = suggest(scan, target, fit, refs, views)
            return grant
        # Only empty, private provisional rooms may disappear. No published
        # geometry or other participant may be stranded by a late retry.
        if (
            source.version
            or db.scalar(
                select(SceneScan.id).where(SceneScan.scene_id == source.id, SceneScan.id != scan.id)
            )
            or db.scalar(
                select(Sensor.id).where(Sensor.scene_id == source.id, Sensor.id != device.id)
            )
        ):
            raise ConflictError("Place already in use")
        version = target.version
        place = scene(db, target.id, lock=True)
        if place.version != version and db.scalar(
            select(Revision.version).where(
                Revision.scene_id == place.id,
                Revision.version > version,
                Revision.op == "remove",
                Revision.element_id.like("kf:%"),
            )
        ):
            raise ConflictError("Place baseline changed")
        scan.result = "confirmed" if value.choice else "matched"
        scan.pose = pose_of(fit.transform)
        scan.method = "sift-rgbd-icp"
        scan.residuals = fit.stats
        device.scene_id = scan.scene_id = place.id
        db.flush()
        db.delete(source)
        place_graph.start_link(db, place.id, scan, fit, now)
    else:
        scan.result = "new"
        scan.scene_group, scan.placement = scan.id, "locked"
    scan.seed = None
    publish_views(db, place, scan, views, now)
    grant = grant_for(settings, scan, device)
    return grant


def check_target(db: Session, head: Scene, simulated: bool) -> None:
    if db.scalar(
        select(Sensor.id).where(Sensor.scene_id == head.id, Sensor.simulated != simulated)
    ) or db.scalar(
        select(SceneScan.id).where(
            SceneScan.scene_id == head.id,
            SceneScan.result == "pending",
            SceneScan.method.not_in(("direct", browser_scan.UPLOADING)),
        )
    ):
        raise ConflictError("Incompatible or provisional place")


#: The phone waits on its start answer: seconds the pair-by-pair match may add to it.
AGREE_BUDGET_S = 3.0


def direct(db: Session, head: Scene, scan: SceneScan, value: s.MatchScan) -> None:
    # The person picked the place: membership, not a transform. Never use a weak fit
    # or update the existing centre from a revisit.
    views = observations(value)
    now = utcnow()
    place_graph.remember_location(scan, value.location)
    place_graph.remember_session(db, scan, value)
    value = place_graph.with_session(scan, value)
    refs = baseline(db, head.id)
    if not refs and founding(db, head.id, scan.id):
        # The first visit to an empty place (a new place paired from the
        # laptop) sets its frame, as an untargeted first scan does.
        if head.centre is None and value.location:
            head.centre = point(value.location)
        scan.result = "new"
        scan.method = "origin"
        scan.scene_group, scan.placement = scan.id, "locked"
        publish_views(db, head, scan, views, now)
        return
    fit = place_fit(views, refs, time.monotonic() + AGREE_BUDGET_S) if views else None
    if fit and fit.automatic:
        scan.result = "confirmed"
        scan.pose = pose_of(fit.transform)
        scan.method = "sift-rgbd-icp"
        scan.residuals = fit.stats
        place_graph.start_link(db, head.id, scan, fit, now)
        publish_views(db, head, scan, views, now)
        return
    scan.residuals = fit.stats if fit else {}
    previous = place_graph.relocalized_source(db, head.id, scan, value)
    if previous is not None:
        # The phone restored `previous`'s saved ARWorldMap: once ARKit relocalizes, this
        # scan's tracking frame is that scan's, so it streams through the same pose.
        scan.result = "relocalized" if value.relocalized else "approximate"
        scan.method = "arkit-worldmap"
        scan.pose = list(previous.pose)
        scan.previous_scan_id = previous.id
        if value.relocalized:
            place_graph.relocalized(db, head.id, scan, previous, value.relocalized_at, now)
            scan.scene_group = previous.scene_group or previous.id
            scan.placement = place_graph.tracked(previous.placement)
            scan.uncertainty_m = math.hypot(previous.uncertainty_m or 0, place_graph.RELOCALIZED_M)
            scan.uncertainty_deg = math.hypot(
                previous.uncertainty_deg or 0, place_graph.RELOCALIZED_DEG
            )
        else:
            # Until ARKit relocalizes, this frame is a guess: keep the scene apart.
            scan.scene_group, scan.placement = scan.id, "approximate"
            scan.uncertainty_m, scan.uncertainty_deg = previous.uncertainty_m, 180.0
        publish_views(db, head, scan, views, now)
        return
    # No measured link: an approximate scene of its own, placed by GPS and compass. It
    # streams in the place frame through that guess and is shown, not hidden; the
    # re-align after upload replaces the guess once anything links it.
    prior = place_graph.approximate(
        scan, place_graph.reference(place_graph.place_scans(db, head.id))
    )
    scan.result = "approximate"
    scan.method = "gps-compass" if prior.sigma_m is not None else "unplaced"
    scan.pose = pose_of(prior.pose)
    scan.scene_group, scan.placement = scan.id, "approximate"
    scan.uncertainty_m, scan.uncertainty_deg = prior.sigma_m, prior.sigma_deg
    publish_views(db, head, scan, views, now)


@place_router.post("/{place_id}/observations", dependencies=operator, status_code=201)
def upload_views(
    place_id: UUID,
    value: s.PlaceObservation,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
) -> s.ScanRead:
    views = observations(value)
    head = scene(db, place_id, lock=True)
    check_target(db, head, False)
    owner = gate.creator(request)
    if owner != FOUNDER_ACCOUNT_ID:
        usage.spend(db, settings, owner, "scan")
    now = utcnow()
    device = Sensor(
        id=uuid4(),
        scene_id=head.id,
        name="Upload",
        kind="phone",
        simulated=False,
        registered_at=now,
    )
    db.add(device)
    db.flush()
    scan = SceneScan(
        id=uuid4(),
        scene_id=head.id,
        sensor_id=device.id,
        started_at=now,
        stopped_at=now,
        result="confirmed",
        method="place-frame",
    )
    db.add(scan)
    db.flush()
    publish_views(db, head, scan, views, now)
    result = s.ScanRead.model_validate(scan)
    save(db)
    return result


def pairing_read(place: Scene, code: str, expires: datetime) -> s.PairingRead:
    link = place_pairing.SCHEME + code
    return s.PairingRead(
        place_id=place.id,
        name=place.name,
        code=place_pairing.display(code),
        link=link,
        expires_at=expires,
        qr_svg=place_pairing.qr(link),
    )


NO_STORE = {"Cache-Control": "no-store"}


@place_router.post("/pairing", dependencies=operator, status_code=201)
def new_paired_place(
    value: s.PairingCreate,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    response: Response,
) -> s.PairingRead:
    """A new, empty phone place and a code to pair a phone with it.

    The first phone visit sets the place's frame. Phone-owned, so the phone key
    can join it; the daily new-place budget is not charged (the operator made it).
    A signed-in customer's place is theirs, and counts toward how many they may keep.
    """
    owner = gate.creator(request)
    if owner != FOUNDER_ACCOUNT_ID:
        usage.admit_new_place(db, settings, owner)
    place = Scene(id=uuid4(), name=value.name, phone_owned=True, owner_id=owner)
    db.add(place)
    db.flush()
    code, expires = place_pairing.issue(db, place)
    result = pairing_read(place, code, expires)
    save(db)
    response.headers.update(NO_STORE)
    return result


@place_router.post("/{place_id}/pairing", dependencies=operator, status_code=201)
def pair_place(place_id: UUID, db: DbSession, response: Response) -> s.PairingRead:
    """A fresh code for an existing phone place. Earlier unused codes stop working."""
    place = scene(db, place_id, lock=True)
    code, expires = place_pairing.issue(db, place)
    result = pairing_read(place, code, expires)
    save(db)
    response.headers.update(NO_STORE)
    return result


@place_router.post("/pairing/redeem", dependencies=[RequireWriteOrPhoneKey, LimitPairing])
def redeem_pairing(
    value: s.PairingRedeem, request: Request, db: DbSession, settings: SettingsDep
) -> s.PairedPlace:
    """Spend a code once. The phone then names `placeId` on `POST /places/phone`."""
    device = device_hash(request)
    place_id = place_pairing.redeem(db, value.code, device)
    # A hidden place must not disclose its UUID through a scene lookup error.
    place = db.get(Scene, place_id, populate_existing=True)
    if place is None or place.deleted_at is not None or not place.phone_owned:
        raise NotFoundError("pairing", "code")
    if place.owner_id == GUEST_ACCOUNT_ID:
        # A visitor's place, opened in the app from the one QR code: it is theirs from here.
        guest_scans.claim(db, settings, place, gate.creator(request))
    if place.owner_id != gate.creator(request):
        # Another account's code: nothing is committed, so it stays good for its owner.
        raise NotFoundError("pairing", "code")
    if device:
        browser_pairing.remember(db, device, place.id, paired=True)
    result = s.PairedPlace(place_id=place.id, name=place.name)
    save(db)
    return result


@place_router.post("/phone", dependencies=phone_auth, status_code=201)
@router.post("/phone", dependencies=phone_auth, status_code=201)
def start_phone(
    value: s.PhoneScan, request: Request, db: DbSession, settings: SettingsDep
) -> s.Grant:
    lock_scan(db, value.scan_id)
    phone = request.state.api_credential == "phone"
    digest = device_hash(request)
    owner = gate.creator(request)
    if existing := db.get(SceneScan, value.scan_id):
        check_scan(request, existing)
        head = db.get(Scene, existing.scene_id)
        if existing.deleted_at or head is None or head.owner_id != owner:
            raise NotFoundError("scan", value.scan_id)
        scan_build.authorize(scene(db, existing.scene_id), phone=phone)
        if value.place_id is not None and existing.scene_id != value.place_id:
            raise ConflictError("Scan already belongs to another place")
        original = db.get(Sensor, existing.sensor_id) if existing.sensor_id else None
        if not original:
            raise ConflictError("Phone sensor unavailable")
        grant = grant_for(settings, existing, original)
        if settings.rights and not gate.caller_of(request).person_id:
            scene(db, head.id, lock=True)
            consents.record_guest(db, settings, head.id, "phone")
            db.commit()
        return grant
    if phone and value.place_id is None:
        # The budget limits new places. Revisiting an authorized place adds a
        # visit to existing storage and must not be refused by it.
        phone_access.creation_budget(db, settings, starting_scene=True)
    if gate.caller_of(request).kind == "customer" and owner != FOUNDER_ACCOUNT_ID:
        # Counted here, once per new scan: the phone retries this call after a lost reply.
        usage.spend(db, settings, owner, "scan", new_place=value.place_id is None)
    with db.begin_nested():
        if value.place_id is not None:
            source = scene(db, value.place_id, lock=True)
            if source.owner_id != owner:
                raise NotFoundError("scene", value.place_id)
            scan_build.authorize(source, phone=phone)
            check_target(db, source, value.simulated)
        else:
            source = Scene(id=uuid4(), name=value.name, phone_owned=phone, owner_id=owner)
        device = Sensor(
            id=uuid4(),
            scene_id=source.id,
            name="iPhone",
            kind="phone",
            simulated=value.simulated,
            device_hash=digest,
        )
        db.add_all([source, device])
        db.flush()
        if settings.rights and not gate.caller_of(request).person_id:
            consents.record_guest(db, settings, source.id, "phone")
        if phone and digest and value.place_id is None:
            browser_pairing.remember(db, digest, source.id, paired=False)
        scan = SceneScan(
            id=value.scan_id,
            scene_id=source.id,
            sensor_id=device.id,
            result="pending",
            joined=value.place_id is not None,
            device_hash=digest,
        )
        db.add(scan)
        try:
            db.flush()
        except IntegrityError as exc:
            if (
                settings.tenant_rls
                and getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
                == "scene_scans_pkey"
            ):
                raise NotFoundError("scan", value.scan_id) from exc
            raise
        # Kept from the start call: a provisional visit's match carries only keyframes.
        place_graph.remember_location(scan, value.location)
        place_graph.remember_session(db, scan, value)
        if value.place_id is not None:
            # The place row is locked. A simultaneous second start sees the
            # first visit even if it has yet to publish a mesh or keyframe.
            empty = (
                value.keyframes
                and source.version == 0
                and db.scalar(
                    select(SceneScan.id)
                    .where(SceneScan.scene_id == source.id, SceneScan.id != scan.id)
                    .limit(1)
                )
                is None
            )
            if value.provisional and not empty:
                scan.method = "direct"
            else:
                direct(db, source, scan, value)
            grant = grant_for(settings, scan, device)
        else:
            grant = decide(
                db,
                settings,
                source,
                scan,
                device,
                value,
                defer=value.choice != "new"
                and (value.provisional or bool(value.location and not value.keyframes)),
            )

    save(db)
    return grant


@place_router.post("/phone/{scan_id}/match", dependencies=phone_auth)
@router.post("/phone/{scan_id}/match", dependencies=phone_auth)
def match_scan(
    scan_id: UUID, value: s.MatchScan, request: Request, db: DbSession, settings: SettingsDep
) -> s.Grant:
    lock_scan(db, scan_id)
    scan = db.get(SceneScan, scan_id)
    if not scan or scan.deleted_at:
        raise NotFoundError("scan", scan_id)
    head = scene(db, scan.scene_id, lock=True)
    scan_build.authorize(head, phone=request.state.api_credential == "phone")
    db.refresh(scan, with_for_update=True)
    check_scan(request, scan)
    if scan.deleted_at:
        raise NotFoundError("scan", scan_id)
    device = db.get(Sensor, scan.sensor_id) if scan.sensor_id else None
    if not device or device.retired or device.scene_id != head.id or device.kind != "phone":
        raise ConflictError("Phone sensor unavailable")
    if (digest := device_hash(request)) and scan.device_hash is None:
        # Older builds sent the header only on match. Bind once, never rebind.
        scan.device_hash = device.device_hash = digest
    if scan.result != "pending" or scan.stopped_at:
        return grant_for(settings, scan, device)
    with db.begin_nested():
        if scan.method == "direct":
            direct(db, head, scan, value)
            grant = grant_for(settings, scan, device)
        else:
            grant = decide(db, settings, head, scan, device, value)
    save(db)
    return grant


@place_router.get(
    "/phone/{scan_id}/suggestion/thumbnail", dependencies=phone_auth, response_class=Response
)
def suggestion_thumbnail(scan_id: UUID, request: Request, db: DbSession) -> Response:
    """The offered place's cover (<= 320 px) for a scan still deciding."""
    scan = db.get(SceneScan, scan_id)
    if not scan or scan.deleted_at or scan.result != "pending" or not scan.seed:
        raise NotFoundError("suggestion", scan_id)
    check_scan(request, scan)
    phone = request.state.api_credential == "phone"
    scan_build.authorize(scene(db, scan.scene_id), phone=phone)
    place = scene(db, UUID(scan.seed["place"]))
    scan_build.authorize(place, phone=phone)
    version = cover_version(db, place.id)
    preview = db.get(ScenePreview, (place.id, version)) if version else None
    if not preview:
        raise NotFoundError("thumbnail", scan_id)
    return Response(
        thumbnail(preview_pixels(db, preview), (320, 320)),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


def cover_turn(db: Session, scene_id: UUID, version: int) -> int:
    """How far to turn a cover so the place stands up, 0 for a photo stored as it was seen."""
    element = db.scalar(
        select(Element).where(Element.scene_id == scene_id, Element.version == version)
    )
    pose = element.data.get("pose") if element else None
    if element is None or not pose or len(pose) < 7:
        return 0
    try:
        sensor = db.get(Sensor, UUID(element.id.split(":")[1]))
    except (IndexError, ValueError):
        sensor = None
    # A web page draws the picture the way it is held; only a phone app keeps sensor space.
    return 0 if sensor and sensor.kind == "browser" else keyframes.turn_upright(pose)


@router.get("/{scene_id}/thumbnail/{version}", dependencies=viewer, response_class=Response)
def cover(scene_id: UUID, version: int, db: DbSession) -> Response:
    preview = visible_preview(db, scene_id, version, lazy=True)
    # Built once per immutable version; visibility above is still checked on every read.
    data = keyframes.variant(
        (str(scene_id), version, COVER),
        b"",
        lambda: thumbnail(preview_pixels(db, preview), turn=cover_turn(db, scene_id, version)),
    )
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/{scene_id}/scans/{scan_id}/move", dependencies=operator)
def move_scan(scene_id: UUID, scan_id: UUID, value: s.MoveScan, db: DbSession) -> s.ScanRead:
    """Serialize both heads in UUID order and commit both sides or neither."""
    result, _ = transfer(db, scene_id, scan_id, value, archive=False)
    save(db)
    return result


def transfer(
    db: Session, scene_id: UUID, scan_id: UUID, value: s.MoveScan, *, archive: bool
) -> tuple[s.ScanRead, UUID]:
    if value.scene_id == scene_id:
        raise ConflictError("Same place")
    lock_scan(db, scan_id)
    with db.begin_nested():
        places = {key: scene(db, key, lock=True) for key in sorted([scene_id, value.scene_id])}
        source, dest = places[scene_id], places[value.scene_id]
        scan = db.get(SceneScan, scan_id, with_for_update=True)
        if not scan or scan.scene_id != scene_id or scan.deleted_at:
            raise NotFoundError("scan", scan_id)
        if dest.phone_owned != source.phone_owned or not scan.stopped_at or not scan.sensor_id:
            raise ConflictError("Incompatible place or unfinished scan")
        device = db.get(Sensor, scan.sensor_id, with_for_update=True)
        if not device or device.scene_id != source.id or device.retired:
            raise ConflictError("Phone sensor unavailable")
        if db.scalar(
            select(Sensor.id).where(
                Sensor.scene_id == dest.id, Sensor.simulated != device.simulated
            )
        ):
            raise ConflictError("Incompatible sensor")
        views = baseline(db, source.id, device.id)
        fit = solve(views, baseline(db, dest.id))
        if not fit or not fit.automatic:
            raise ConflictError("Cannot register scan")
        now = utcnow()
        old = s.ScanRead.model_validate(scan)
        device.retired = True
        device.retired_at = now
        new = Sensor(
            registered_at=scan.started_at,
            id=uuid4(),
            scene_id=dest.id,
            name=device.name,
            kind=device.kind,
            simulated=device.simulated,
            device_hash=device.device_hash,
        )
        db.add(new)
        db.flush()
        scan.sensor_id = new.id
        scan.scene_id = dest.id
        scan.pose = pose_of(fit.transform @ matrix(scan.pose))
        scan.result = "moved"
        scan.method = "sift-rgbd-icp"
        scan.residuals = fit.stats
        # Measured into the destination: its founding scene, linked to its founding scan.
        db.flush()
        place_graph.start_link(db, dest.id, scan, Fit(matrix(scan.pose), dict(fit.stats)), now)
        copied: dict[str, int] = {}
        existing = [] if archive else visible_elements(db, dest.id, now, now)
        for row in visible_elements(db, source.id, now, now, include_unregistered=True):
            # A bulk fold leaves the original room intact. Only copy the
            # independent RGB-D and mesh evidence, never overwrite shared models.
            if archive and (row.layer, row.class_name) not in {
                ("photo", "keyframe"),
                ("mesh", "chunk"),
                ("real", "mesh-lod"),
                ("real", "mesh-blocks"),
            }:
                continue
            if row.id == "tile:place" and any(
                ref.startswith(f"kf:{device.id}:") for ref in row.evidence_refs
            ):
                # Mixed splats cannot be rigidly split. Reveal their surviving
                # RGB-D inputs while build-up re-fits the affected tile.
                append(
                    db,
                    source,
                    s.RevisionCreate(op="remove", id=row.id, effective_at=row.created_at),
                    now,
                )
                continue
            if not belongs(row, device.id):
                continue
            write = rebase(db, source.id, dest.id, device.id, new.id, fit.transform, row, existing)
            revision = append_rebased(db, source.id, dest, write, row, now)
            if archive and revision.element_id:
                copied[revision.element_id] = revision.version
            else:
                append(db, source, without_visit(db, source.id, device.id, row), now)
        if archive and not copied:
            raise ConflictError("Missing portable keyframes")
        result = s.ScanRead.model_validate(scan)
        for place, kind, record in ((source, "departed", old), (dest, "arrived", result)):
            event = s.EventCreate(
                time=now,
                kind=kind,
                element_refs=[],
                payload={
                    "label": "Scan",
                    "provenance": "observed",
                    "scan": record.model_dump(mode="json", by_alias=True),
                },
            )
            if archive and kind == "departed":
                event.payload.update(
                    mergedInto=str(dest.id), copied=copied, replacement=str(new.id)
                )
            revision = append(db, place, s.RevisionCreate(op="event", event=event), now)
            if kind == "departed":
                departure = revision.event_id
    assert departure is not None
    return result, departure


# --- One place, many scenes (app/services/place_graph.py) -------------------------------


@place_router.get("/{scene_id}/scenes", dependencies=viewer)
def list_scenes(scene_id: UUID, db: DbSession) -> ps.PlaceScenes:
    """The place's scenes: groups of scans, how each is placed, and the links between."""
    scene(db, scene_id)
    return ps.PlaceScenes.model_validate(place_graph.scenes(db, scene_id))


@place_router.post("/{scene_id}/scans/{scan_id}/realign", dependencies=operator)
def realign_scan(scene_id: UUID, scan_id: UUID, db: DbSession) -> ps.PlacementBatch:
    """Compare all of a scan's keyframes with the whole place and settle its scenes.

    Runs on its own after a Fast scan's photo pass (app/worker/runner.py); this is the
    manual trigger, for scans without an upload and for backfill.
    """
    lock_scan(db, scan_id)
    result = ps.PlacementBatch.model_validate(place_graph.realign(db, scene_id, scan_id))
    save(db)
    return result


@place_router.post("/{scene_id}/scenes/{group}/pose", dependencies=operator)
def place_scene(
    scene_id: UUID, group: UUID, value: ps.ScenePose, db: DbSession
) -> ps.PlacementBatch:
    """Place a scene by hand. Undoable, and superseded by any measured link."""
    target = place_graph.planar(value.x, value.y, value.z, math.radians(value.yaw_deg))
    summary = place_graph.nudge(
        db,
        scene_id,
        group,
        target,
        adjust=value.mode == "adjust",
        sigma=(value.uncertainty_m, value.uncertainty_deg),
    )
    result = ps.PlacementBatch.model_validate(summary)
    save(db)
    return result


@place_router.post("/{scene_id}/placements/{batch}/undo", dependencies=operator)
def undo_placement(scene_id: UUID, batch: UUID, db: DbSession) -> ps.PlacementBatch:
    """Put back every scan one batch moved, and drop the links and hand pose it added."""
    result = ps.PlacementBatch.model_validate(place_graph.undo(db, scene_id, batch))
    save(db)
    return result
