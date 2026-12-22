"""Operator pairing and a separate, strictly publish-only bridge capability."""

import asyncio
import hashlib
import secrets
from datetime import timedelta
from importlib import import_module
from importlib.util import find_spec
from typing import Annotated
from uuid import UUID, uuid4

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from livekit import api
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.api.v1.scenes import operator, scene
from app.models.base import utcnow
from app.models.scene import PlacePairing, Sensor, TapoBridge
from app.schemas.base import CamelModel
from app.schemas.scene import Grant
from app.services import place_pairing
from app.services.errors import ConflictError, UnauthorizedError

# PROVISIONAL: use a normal import once cost-caps lands. Until then the
# always-on stack has no waker. Let errors inside an installed module surface.
_WAKE = "app.services.live_wake"
live_wake = import_module(_WAKE) if find_spec(_WAKE) else None

router = APIRouter(tags=["scenes"])
CODE_SECONDS = 180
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


@router.post("/tapo/exchange")
def exchange(code: Code, db: DbSession, response: Response) -> Credential:
    response.headers["Cache-Control"] = "no-store"
    # Serialize with pair/revoke and recheck after acquiring the place lock.
    hashed = digest(code.credentials)
    sid = db.scalar(
        select(PlacePairing.scene_id).where(
            PlacePairing.kind == "bridge",
            PlacePairing.code_hash == hashed,
            PlacePairing.redeemed_at.is_(None),
        )
    )
    if not sid:
        raise UnauthorizedError("Invalid code")
    scene(db, sid, lock=True)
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
            .where(Sensor.scene_id == sid, Sensor.bridge_slot.is_not(None), ~Sensor.retired)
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
    scene(db, sid)
    sensors = roster(db, sid)
    if len(sensors) != 3 or any(s.kind != "tapo" for s in sensors):
        raise UnauthorizedError("Bridge unavailable")
    return sid, sensors


@router.post("/tapo/lease", status_code=204)
def lease(db: DbSession, token: Token, settings: SettingsDep) -> None:
    authorize(db, token)
    # The supervisor can exit while the room stays connected. Retry through
    # existing leases without checking Fly on every two-second heartbeat.
    if live_wake is not None:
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
    if live_wake is not None:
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
