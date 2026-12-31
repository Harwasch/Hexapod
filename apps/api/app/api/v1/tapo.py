"""Operator pairing and a separate, strictly publish-only bridge capability."""

import asyncio
import hashlib
import secrets
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from livekit import api
from pydantic import Field, StrictBool
from sqlalchemy import delete, func, select, text

from app.api.deps import DbSession, RequireWriteToken, SettingsDep
from app.api.v1.scenes import operator, scene
from app.models.base import utcnow
from app.models.scene import PlacePairing, Sensor, TapoBridge
from app.schemas.base import CamelModel
from app.schemas.scene import Grant
from app.services import live_wake, place_pairing
from app.services.errors import ConflictError, UnauthorizedError
from app.services.ratelimit import RateLimited, client_key
from app.services.scene_history import deleted_sensors

router = APIRouter(tags=["scenes"])
CODE_SECONDS = 180
DEVICE_LIMIT = 1024
DEVICE_LIMIT_LOCK = 0x5441_504F
place = "/scenes/{scene_id}/tapo"
Code = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer(scheme_name="tapoCode"))]
Token = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer(scheme_name="tapoBridge"))]


class Pairing(CamelModel):
    code: str
    seconds: int


class Paired(CamelModel):
    paired: bool


class Credential(CamelModel):
    token: str


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


@router.get(place, dependencies=operator)
def status(scene_id: UUID, db: DbSession, response: Response) -> Paired:
    response.headers["Cache-Control"] = "no-store"
    scene(db, scene_id)
    return Paired(paired=db.get(TapoBridge, scene_id) is not None)


@router.post(place, dependencies=operator)
def pair(scene_id: UUID, db: DbSession, response: Response) -> Pairing:
    response.headers["Cache-Control"] = "no-store"
    scene(db, scene_id, lock=True)
    if db.get(TapoBridge, scene_id) is not None:
        raise ConflictError("Already paired")
    code = secrets.token_urlsafe(24)
    place_pairing.replace(
        db, scene_id, "bridge", digest(code), utcnow(), timedelta(seconds=CODE_SECONDS)
    )
    db.commit()
    return Pairing(code=code, seconds=CODE_SECONDS)


class Computer(CamelModel):
    computer: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9 _-]+$")


class DeviceInfo(Computer):
    word: str


class Match(DeviceInfo):
    different_network: bool
    age_seconds: int


class Invitation(DeviceInfo):
    request_id: str
    poll: str


class Ticket(CamelModel):
    request_id: str = Field(min_length=43, max_length=43)


class Decision(Ticket):
    approve: StrictBool
    word_matches: StrictBool = False
    confirm_different_network: StrictBool = False


class Waiting(CamelModel):
    state: Literal["pending", "denied", "expired", "approved"]
    token: str | None = None


def signed_in(settings: SettingsDep) -> None:
    # Even the local open-write configuration must not silently approve a device.
    if not settings.api_write_token:
        raise UnauthorizedError("Sign in as an operator")


approval = [RequireWriteToken, Depends(signed_in)]


def network(ticket: str, request: Request, settings: SettingsDep) -> str | None:
    key = client_key(request, settings)
    # Never compare two missing addresses as a known network. The high-entropy
    # ticket keeps the stored digest unlinkable across requests from one IP.
    return digest(f"{ticket}:{key}") if key != "unknown" else None


def cleanup(db: DbSession) -> None:
    removed = db.scalar(
        delete(PlacePairing)
        .where(PlacePairing.request_hash.is_not(None), PlacePairing.expires_at <= utcnow())
        .returning(PlacePairing.id)
    )
    if removed is not None:
        # Keep cleanup even if a subsequent decision returns 410. Run before
        # taking the scene lock so the two lock orders cannot deadlock.
        db.commit()


@router.post("/tapo/device")
def start_device(
    value: Computer, db: DbSession, response: Response, request: Request, settings: SettingsDep
) -> Invitation:
    response.headers["Cache-Control"] = "no-store"
    cleanup(db)
    # Serialize count + insertion across machines. Polling and decisions
    # need no global lock and can only decrease the pending count.
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": DEVICE_LIMIT_LOCK})
    count = db.scalar(
        select(func.count())
        .select_from(PlacePairing)
        .where(
            PlacePairing.request_hash.is_not(None),
            PlacePairing.redeemed_at.is_(None),
        )
    )
    if count is not None and count >= DEVICE_LIMIT:
        raise RateLimited(60)
    now = utcnow()
    ticket = secrets.token_urlsafe(32)
    poll = secrets.token_urlsafe(32)
    word = (
        secrets.choice(
            [
                "Pine",
                "Moon",
                "Lake",
                "Sky",
                "Oak",
                "Fox",
                "Sun",
                "Owl",
                "Moss",
                "Leaf",
                "Wave",
                "Star",
            ]
        )
        + "-"
        + str(secrets.randbelow(900) + 100)
    )
    db.add(
        PlacePairing(
            kind="bridge",
            code_hash=digest(poll),
            request_hash=digest(ticket),
            requester_hash=network(ticket, request, settings) or digest(secrets.token_urlsafe(32)),
            created_at=now,
            computer=value.computer,
            word=word,
            expires_at=now + place_pairing.LIFETIME,
        )
    )
    db.commit()
    return Invitation(computer=value.computer, word=word, request_id=ticket, poll=poll)


def pending(db: DbSession, value: Ticket) -> PlacePairing:
    row = db.scalar(
        select(PlacePairing)
        .where(
            PlacePairing.kind == "bridge",
            PlacePairing.request_hash == digest(value.request_id),
            PlacePairing.requester_hash.is_not(None),
            PlacePairing.redeemed_at.is_(None),
            PlacePairing.scene_id.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not row or row.expires_at <= utcnow():
        raise HTTPException(410, "Request unavailable")
    return row


@router.post("/tapo/preview", dependencies=approval)
def preview(
    value: Ticket, db: DbSession, response: Response, request: Request, settings: SettingsDep
) -> Match:
    response.headers["Cache-Control"] = "no-store"
    if settings.tenant_rls:
        db.info["bridge_request"] = digest(value.request_id)
    row = pending(db, value)
    assert row.computer and row.word
    return Match(
        computer=row.computer,
        word=row.word,
        age_seconds=max(0, int((utcnow() - row.created_at).total_seconds())),
        different_network=row.requester_hash != network(value.request_id, request, settings),
    )


@router.post(place + "/device", dependencies=approval, status_code=204)
def decide(
    scene_id: UUID, value: Decision, db: DbSession, request: Request, settings: SettingsDep
) -> None:
    if settings.tenant_rls:
        db.info["bridge_request"] = digest(value.request_id)
    cleanup(db)
    scene(db, scene_id, lock=True)
    row = pending(db, value)
    if value.approve:
        if not value.word_matches:
            raise HTTPException(422, "Compare the word in WorldOps Bridge")
        if not value.confirm_different_network and row.requester_hash != network(
            value.request_id, request, settings
        ):
            raise HTTPException(428, "Confirm the bridge on a different network")
        if db.get(TapoBridge, scene_id) is not None:
            raise ConflictError("Already paired")
        # One outstanding approval or paste code per place. Revoke cancels either.
        place_pairing.cancel(db, scene_id, "bridge")
        row.scene_id = scene_id
    else:
        row.redeemed_at = utcnow()
    db.commit()


@router.post("/tapo/poll")
def poll_device(code: Code, db: DbSession, response: Response) -> Waiting:
    response.headers["Cache-Control"] = "no-store"
    if len(code.credentials) != 43:
        raise UnauthorizedError("Invalid poll credential")
    cleanup(db)
    hashed = digest(code.credentials)
    row = db.scalar(
        select(PlacePairing).where(
            PlacePairing.kind == "bridge",
            PlacePairing.request_hash.is_not(None),
            PlacePairing.requester_hash.is_not(None),
            PlacePairing.code_hash == hashed,
        )
    )
    if not row or row.expires_at <= utcnow():
        return Waiting(state="expired")
    if row.redeemed_at:
        return Waiting(state="denied" if row.scene_id is None else "expired")
    if not row.scene_id:
        return Waiting(state="pending")
    try:
        credential = issue_bridge(db, row.scene_id, hashed)
    except UnauthorizedError:
        # Another poll or revocation consumed the request while we waited
        # for the scene lock. Never replay the issued credential.
        return Waiting(state="expired")
    return Waiting(state="approved", token=credential.token)


@router.post("/tapo/exchange")
def exchange(code: Code, db: DbSession, response: Response) -> Credential:
    response.headers["Cache-Control"] = "no-store"
    # Serialize with pair/revoke and recheck after acquiring the place lock.
    hashed = digest(code.credentials)
    sid = db.scalar(
        select(PlacePairing.scene_id).where(
            PlacePairing.kind == "bridge",
            PlacePairing.request_hash.is_(None),
            PlacePairing.code_hash == hashed,
            PlacePairing.redeemed_at.is_(None),
        )
    )
    if not sid:
        raise UnauthorizedError("Invalid code")
    return issue_bridge(db, sid, hashed)


def issue_bridge(db: DbSession, sid: UUID, hashed: str) -> Credential:
    from app.api.gate import device_owner

    place = scene(db, sid, lock=True)
    if db.info.get("rights_settings"):
        device_owner(db, place.owner_id)
    if place_pairing.spend(db, "bridge", hashed, utcnow()) != sid:
        raise UnauthorizedError("Invalid code")
    secret = secrets.token_urlsafe(32)
    db.add(TapoBridge(scene_id=sid, token_hash=digest(secret)))
    for slot in range(1, 4):
        db.add(
            Sensor(
                scene_id=sid, name=f"Tapo {slot}", kind="tapo", simulated=False, bridge_slot=slot
            )
        )
    db.commit()
    return Credential(token=secret)


def roster(db: DbSession, sid: UUID) -> list[Sensor]:
    return list(
        db.scalars(
            select(Sensor)
            .where(
                Sensor.scene_id == sid,
                Sensor.bridge_slot.is_not(None),
                ~Sensor.retired,
                Sensor.id.not_in(deleted_sensors(db, sid)),
            )
            .order_by(Sensor.bridge_slot)
        )
    )


def authorize(db: DbSession, token: Token) -> tuple[UUID, list[Sensor]]:
    sid = db.scalar(
        select(TapoBridge.scene_id)
        .where(TapoBridge.token_hash == digest(token.credentials))
        .with_for_update()
    )
    if not sid:
        raise UnauthorizedError("Bridge unavailable", code="tapo_bridge_revoked")
    from app.api.gate import device_owner

    place = scene(db, sid)
    if db.info.get("rights_settings"):
        device_owner(db, place.owner_id)
    sensors = roster(db, sid)
    if len(sensors) != 3 or any(s.kind != "tapo" for s in sensors):
        raise UnauthorizedError("Bridge unavailable")
    return sid, sensors


@router.get("/tapo/status")
def device_status(db: DbSession, token: Token, response: Response) -> Paired:
    # This check takes no place id and cannot enumerate another owner's bridges.
    response.headers["Cache-Control"] = "no-store"
    authorize(db, token)
    return Paired(paired=True)


@router.post("/tapo/lease", status_code=204)
def lease(db: DbSession, token: Token, settings: SettingsDep) -> None:
    authorize(db, token)
    # The supervisor can exit while the room stays connected. Retry through
    # existing leases without checking Fly on every two-second heartbeat.
    age = live_wake.WAKER.wanted_age()
    if age is None or age >= 60:
        live_wake.WAKER.nudge(settings)


@router.post("/tapo/publish")
def publish(db: DbSession, settings: SettingsDep, token: Token, response: Response) -> list[Grant]:
    response.headers["Cache-Control"] = "no-store"
    sid, sensors = authorize(db, token)
    if not settings.livekit_url or not settings.livekit_api_key or not settings.livekit_api_secret:
        raise HTTPException(503, "Room unavailable")
    grants = []
    for sensor in sensors:
        identity = f"sensor:{sensor.id}"
        jwt = (
            api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_identity(identity)
            .with_attributes({"grantId": uuid4().hex, "bridge": "tapo"})
            .with_ttl(timedelta(seconds=30))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=f"scene-{sid}",
                    can_publish=True,
                    can_publish_sources=["camera"],
                    can_subscribe=False,
                    can_publish_data=True,
                )
            )
            .to_jwt()
        )
        grants.append(Grant(url=settings.livekit_url, token=jwt, scene_id=sid, identity=identity))
    live_wake.WAKER.nudge(settings)
    return grants


async def disconnect(settings: SettingsDep, sid: UUID, ids: list[UUID]) -> None:
    if not ids or not settings.livekit_url:
        return
    # The database revocation is durable even if the room is unreachable.
    try:
        async with (
            asyncio.timeout(3),
            api.LiveKitAPI(
                settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret
            ) as client,
        ):
            await asyncio.gather(
                *(
                    client.room.remove_participant(
                        api.RoomParticipantIdentity(room=f"scene-{sid}", identity=f"sensor:{i}")
                    )
                    for i in ids
                ),
                return_exceptions=True,
            )
    except (TimeoutError, aiohttp.ClientError, ValueError):
        pass


@router.delete(place, dependencies=operator, status_code=204)
def revoke(scene_id: UUID, db: DbSession, settings: SettingsDep) -> None:
    scene(db, scene_id, lock=True)
    place_pairing.cancel(db, scene_id, "bridge")
    row = db.get(TapoBridge, scene_id, with_for_update=True)
    if not row:
        db.commit()
        return
    sensors = roster(db, scene_id)
    ids = [s.id for s in sensors]
    for sensor in sensors:
        sensor.retired = True
        sensor.retired_at = utcnow()
    db.delete(row)
    db.commit()
    asyncio.run(disconnect(settings, scene_id, ids))
