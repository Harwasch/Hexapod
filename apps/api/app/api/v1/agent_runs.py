"""Owner, runner and kit operations for a modeling run."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select

from app.api.deps import DbSession, RequireWriteToken, SettingsDep, Storage
from app.api.gate import caller_of, require_place_key
from app.api.v1.scenes import scene
from app.config import Settings
from app.db import get_session_factory
from app.models.agent_run import LIVE_STATUSES, AgentCharge, AgentRun
from app.models.base import utcnow
from app.schemas import agent_run as s
from app.services import agent_money, agent_runs, consents
from app.services.errors import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.services.place_keys import PlaceGrant
from app.storage import S3Storage, StorageUnavailableError

log = logging.getLogger(__name__)


def _pass(settings: Settings) -> None:
    with get_session_factory()() as db:
        agent_runs.sweep(db, settings)


async def _periodic(settings: Settings) -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(_pass, settings)
        except Exception:
            log.exception("Agent run sweep failed")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    task = (
        asyncio.create_task(_periodic(app.state.settings))
        if app.state.settings.is_production
        else None
    )
    try:
        yield
    finally:
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _owner(request: Request) -> UUID:
    caller = caller_of(request)
    if caller.kind not in ("customer", "operator") or not caller.owner_id:
        raise UnauthorizedError("Sign in to continue")
    return caller.owner_id


def _runner(request: Request) -> None:
    if caller_of(request).service != "agent-runner":
        raise ForbiddenError("Runner service required")


router = APIRouter(tags=["agent-runs"], dependencies=[Depends(_private)], lifespan=lifespan)
root = "/scenes/{scene_id}/agent"
runs = root + "/runs"
one = runs + "/{run_id}"
place_key_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="placeKey",
    description="A run's own place key, as `Authorization: Bearer wo_pk_...`.",
)


def _grant(
    grant: Annotated[PlaceGrant, Depends(require_place_key())],
    _: Annotated[HTTPAuthorizationCredentials | None, Depends(place_key_scheme)],
) -> PlaceGrant:
    # The gate has checked the key. The scheme only puts it in the published contract.
    return grant


# The gate clears customers and the runner. Anyone else needs the write token.
owned = [RequireWriteToken]
service = [RequireWriteToken, Depends(_runner)]
Owner = Annotated[UUID, Depends(_owner)]
Grant = Annotated[PlaceGrant, Depends(_grant)]


@router.get(root + "/options")
def run_options(scene_id: UUID, owner: Owner, db: DbSession, settings: SettingsDep) -> s.RunOptions:
    return agent_runs.options(db, settings, scene(db, scene_id))


@router.post(runs, dependencies=owned)
def create_run(
    scene_id: UUID,
    value: s.AgentRunCreate,
    owner: Owner,
    db: DbSession,
    settings: SettingsDep,
    storage: Storage,
) -> s.RunCreated:
    return agent_runs.create(db, settings, scene_id, owner, value, storage)


@router.get(runs)
def list_runs(
    scene_id: UUID, owner: Owner, db: DbSession, storage: Storage
) -> list[s.AgentRunRead]:
    scene(db, scene_id)
    rows = db.execute(
        select(AgentRun, func.coalesce(func.sum(agent_money.COST), 0))
        .outerjoin(AgentCharge, AgentCharge.run_id == AgentRun.id)
        .group_by(AgentRun.id)
        .where(AgentRun.scene_id == scene_id, AgentRun.owner_id == owner)
        .order_by(AgentRun.created_at.desc())
    )
    return [agent_runs.read(db, row, storage, spent=int(total)) for row, total in rows]


@router.get(one)
def get_run(
    scene_id: UUID, run_id: UUID, owner: Owner, db: DbSession, storage: Storage
) -> s.AgentRunRead:
    scene(db, scene_id)
    run = db.get(AgentRun, run_id)
    if not run or run.scene_id != scene_id or run.owner_id != owner:
        raise NotFoundError("run", run_id)
    return agent_runs.read(db, run, storage)


@router.delete(one, dependencies=owned)
def cancel_run(
    scene_id: UUID, run_id: UUID, owner: Owner, db: DbSession, storage: Storage
) -> s.AgentRunRead:
    scene(db, scene_id)
    run = agent_runs.locked(db, scene_id, run_id)
    agent_runs.finish(db, run, "cancelled", "cancelled")
    db.commit()
    return agent_runs.read(db, run, storage)


@router.post(one + "/terminal", dependencies=owned)
def terminal(
    scene_id: UUID, run_id: UUID, owner: Owner, db: DbSession, settings: SettingsDep
) -> s.TerminalLink:
    run = agent_runs.locked(db, scene_id, run_id)
    agent_runs.check_enabled(db, settings, run)
    adapter = agent_runs.machines
    if run.route != "claude" or run.status != "running" or not run.sandbox_id or not adapter:
        raise ConflictError("Terminal unavailable", code="not_ready")
    try:
        return s.TerminalLink(url=adapter.terminal_link(run, owner_id=owner))
    except Exception:
        raise ConflictError("Terminal unavailable", code="machine_lost") from None


@router.post(one + "/claim", dependencies=service)
def claim_run(
    scene_id: UUID,
    run_id: UUID,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> s.RunClaimed:
    if settings.rights:
        if request.headers.get("X-Provider-Checks") != "1":
            raise ConflictError("Update the runner before claiming a build.")
        response.headers["X-Provider-Checks"] = "1"
    return agent_runs.claim(db, settings, agent_runs.locked(db, scene_id, run_id))


@router.post(one + "/charges", dependencies=service)
def reserve_charge(
    scene_id: UUID, run_id: UUID, value: s.ChargeReserve, db: DbSession, settings: SettingsDep
) -> s.ChargeReserved:
    run = agent_runs.locked(db, scene_id, run_id)
    if run.route == "claude" and value.kind == "machine":
        raise ForbiddenError("The API accounts for hosted machine time")
    return agent_runs.reserve(db, settings, run, value)


@router.patch(one + "/charges/{charge_id}", dependencies=service, status_code=204)
def settle_charge(
    scene_id: UUID,
    run_id: UUID,
    charge_id: UUID,
    value: s.ChargeSettle,
    db: DbSession,
    settings: SettingsDep,
) -> None:
    agent_money.settle(db, settings, agent_runs.locked(db, scene_id, run_id), charge_id, value)
    db.commit()


@router.post(one + "/state", dependencies=service)
def runner_state(
    scene_id: UUID,
    run_id: UUID,
    value: s.RunState,
    db: DbSession,
    settings: SettingsDep,
    storage: Storage,
) -> s.AgentRunRead:
    run = agent_runs.locked(db, scene_id, run_id)
    if run.route != "ours" or run.status not in ("starting", "running"):
        raise ConflictError("Run is not claimed", code=run.reason or "not_ready")
    agent_runs.check_enabled(db, settings, run)
    if value.sandbox_id:
        if run.sandbox_id and value.sandbox_id != run.sandbox_id:
            raise ConflictError("Sandbox changed", code="machine_lost")
        run.sandbox_id = value.sandbox_id
    if value.status == "running":
        agent_runs.check_start(db, run)
        run.started_at = run.started_at or utcnow()
        run.heartbeat_at, run.status = utcnow(), "running"
    else:
        agent_runs.finish(db, run, value.status, value.reason)
    db.commit()
    return agent_runs.read(db, run, storage)


def _key_run(db: DbSession, grant: Grant) -> AgentRun:
    row = agent_runs.for_key(db, grant)
    assert row
    return row


KeyRun = Annotated[AgentRun, Depends(_key_run)]


@router.get("/agent/run")
def kit_run(run: KeyRun, db: DbSession, settings: SettingsDep) -> s.KitRun:
    agent_runs.check_enabled(db, settings, run)
    return s.KitRun.model_validate(
        dict(
            id=run.id,
            route=run.route,
            status=run.status,
            reason=run.reason,
            cap_microusd=run.cap_microusd,
            spent_microusd=agent_money.spent(db, run.id),
        )
    )


@router.post("/agent/run/beat")
def beat(
    run: KeyRun, value: s.RunBeat, db: DbSession, settings: SettingsDep, response: Response
) -> s.BeatReply:
    try:
        agent_runs.check_enabled(db, settings, run)
    except ConflictError:
        return s.BeatReply(stop=True, reason="agent_disabled")
    if settings.rights:
        response.headers["X-OpenAI-Allowed"] = (
            "1" if consents.openai_allowed(db, settings, run) else "0"
        )
    agent_runs.heartbeat(db, settings, run, value)
    db.commit()
    return s.BeatReply(
        stop=run.status not in LIVE_STATUSES, reason=cast(s.RunReason | None, run.reason)
    )


@router.post("/agent/run/save")
def save_work(
    run: KeyRun, value: s.RunSave, db: DbSession, settings: SettingsDep, storage: Storage
) -> s.SaveLink:
    agent_runs.check_enabled(db, settings, run)
    if not isinstance(storage, S3Storage):
        raise StorageUnavailableError("Private storage unavailable")
    key = f"places/{run.scene_id}/agent/work/{run.id}"
    # The generic presign_put signs only Content-Type. Bind the exact length as well,
    # so a client can't declare a small archive and then PUT a larger one.
    url = storage._client.generate_presigned_url(
        "put_object",
        Params={"Bucket": storage.bucket, "Key": key, "ContentLength": value.size_bytes},
        ExpiresIn=300,
    )
    run.save_key = key
    db.commit()
    return s.SaveLink(url=url)
