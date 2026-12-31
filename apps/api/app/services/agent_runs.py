"""Customer run lifecycle. Lock places before runs, then the budget and credit."""

import logging
from collections.abc import Callable
from datetime import timedelta
from importlib.util import find_spec
from typing import Protocol, get_args
from uuid import UUID, uuid4

from sqlalchemy import Select, event, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, SessionTransaction

from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, Account, PlaceKey
from app.models.agent_consent import AgentConsent
from app.models.agent_run import LIVE_STATUSES, AgentCharge, AgentCredit, AgentRun
from app.models.base import utcnow
from app.models.scene import Scene
from app.schemas import agent_run as s
from app.services import agent_machines, place_keys
from app.services import agent_money as money
from app.services.consents import authorize_stage, openai_allowed, permitted
from app.services.errors import ConflictError, InvalidInputError, NotFoundError, UnauthorizedError
from app.services.place_keys import PlaceGrant
from app.storage import ObjectStorage

log = logging.getLogger(__name__)


class Machines(Protocol):
    """Hosted Claude boundary, implemented by the agent_machines module."""

    def start_machine(
        self,
        run: AgentRun,
        *,
        settings: Settings,
        place_key: str,
        worldops_url: str,
        storage: ObjectStorage,
    ) -> str: ...
    def terminal_link(self, run: AgentRun, *, owner_id: UUID) -> str: ...
    def stop_machine(self, sandbox_id: str) -> None: ...


# None without the Modal client: only `computer` works.
machines: Machines | None = agent_machines if find_spec("modal") else None
spawn_ours: Callable[[UUID, UUID], None] | None = agent_machines.spawn_ours if machines else None
# Match machine.lifetime's allowance for a temporary API outage and its final save.
BEAT_GRACE = timedelta(minutes=15)
FINAL_SAVE = timedelta(seconds=60)
START_TIMEOUT = timedelta(minutes=30)
CONSENT_TEXT: dict[s.RunRoute, int] = {"ours": 1, "claude": 1, "computer": 1}


def offered(settings: Settings, owner_id: UUID) -> bool:
    return settings.agent_customers == "on" or (
        settings.agent_customers == "owner" and owner_id == FOUNDER_ACCOUNT_ID
    )


def _credits(owner: UUID) -> Select[tuple[AgentCredit]]:
    return select(AgentCredit).where(
        AgentCredit.owner_id == owner,
        AgentCredit.state == "available",
        or_(AgentCredit.expires_at.is_(None), AgentCredit.expires_at > utcnow()),
    )


def _consents(db: Session, place: Scene) -> dict[str, int]:
    if not place.agent_enabled:
        return {}
    withdrawal = (
        select(func.coalesce(func.max(AgentConsent.seq), 0))
        .where(AgentConsent.scene_id == place.id, ~AgentConsent.enabled)
        .correlate(None)
        .scalar_subquery()
    )
    rows = db.execute(
        select(AgentConsent.route, AgentConsent.text_version, func.max(AgentConsent.seq))
        .where(
            AgentConsent.scene_id == place.id,
            AgentConsent.actor_id == place.owner_id,
            AgentConsent.enabled,
            AgentConsent.route.is_not(None),
            AgentConsent.seq > withdrawal,
        )
        .group_by(AgentConsent.route, AgentConsent.text_version)
    )
    return {
        route: seq for route, version, seq in rows if route and CONSENT_TEXT.get(route) == version
    }


def _allowance(db: Session, settings: Settings, owner: UUID) -> int | None:
    if owner == FOUNDER_ACCOUNT_ID:
        return None
    used = db.scalar(
        select(func.count())
        .select_from(AgentRun)
        .where(
            AgentRun.owner_id == owner,
            AgentRun.route.in_(("claude", "computer")),
            AgentRun.created_at >= utcnow() - timedelta(days=30),
            or_(
                AgentRun.reason.is_(None),
                AgentRun.reason.not_in(("machine_lost", "provider_error")),
            ),
            select(AgentCharge.id)
            .where(AgentCharge.run_id == AgentRun.id, money.COST > 0)
            .exists(),
        )
    )
    return max(0, settings.agent_own_ai_runs_per_month - (used or 0))


def options(db: Session, settings: Settings, place: Scene) -> s.RunOptions:
    if not permitted(db, settings, place.id):
        return s.RunOptions(options=[])
    return _options(db, settings, place, _consents(db, place))


def _options(
    db: Session, settings: Settings, place: Scene, consents: dict[str, int]
) -> s.RunOptions:
    owner = place.owner_id
    builds = (
        None
        if owner == FOUNDER_ACCOUNT_ID
        else db.scalar(select(func.count()).select_from(_credits(owner).subquery()))
    )
    allowance = _allowance(db, settings, owner)
    common: s.Unavailable | None = None
    daily = money.daily_left(db, settings)
    if not offered(settings, owner):
        common = "not_offered"
    elif db.scalar(
        select(AgentRun.id).where(AgentRun.scene_id == place.id, AgentRun.status.in_(LIVE_STATUSES))
    ):
        common = "run_live"
    elif daily <= 0:
        common = "daily_cap"
    routes = []
    for route in get_args(s.RunRoute):
        left = builds if route == "ours" else allowance
        reason = common
        if not reason and route == "claude" and daily < money.machine_interval_cost():
            reason = "daily_cap"
        if not reason and left == 0:
            reason = "plan_required" if route == "ours" else "allowance_used"
        if not reason and (
            (route == "claude" and machines is None)
            or (route == "ours" and not (spawn_ours and settings.agent_runner_key_sha256))
        ):
            reason = "not_ready"
        routes.append(
            s.RouteOption(
                route=route,
                available=not reason,
                reason=reason,
                left=left,
                consent_version=CONSENT_TEXT[route],
                consented=route in consents,
            )
        )
    return s.RunOptions(options=routes)


def _saved(storage: ObjectStorage, key: str | None) -> bool:
    # A signed PUT is only permission. The kit may have died before uploading.
    return bool(key and storage.available and storage.head_object(key))


def read(
    db: Session, run: AgentRun, storage: ObjectStorage, *, spent: int | None = None
) -> s.AgentRunRead:
    return s.AgentRunRead.model_validate(
        dict(
            id=run.id,
            route=run.route,
            status=run.status,
            reason=run.reason,
            cap_microusd=run.cap_microusd,
            spent_microusd=money.spent(db, run.id) if spent is None else spent,
            first_version=run.first_version,
            last_version=run.last_version,
            created_at=run.created_at,
            started_at=run.started_at,
            ended_at=run.ended_at,
            saved=_saved(storage, run.save_key),
        )
    )


def locked(db: Session, scene_id: UUID, run_id: UUID) -> AgentRun:
    place = db.get(Scene, scene_id, with_for_update=True, populate_existing=True)
    row = db.scalar(
        select(AgentRun)
        .where(AgentRun.id == run_id, AgentRun.scene_id == scene_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not place or not row or place.owner_id != row.owner_id:
        raise NotFoundError("run", run_id)
    return row


def _issue(db: Session, run: AgentRun, settings: Settings) -> str:
    if run.key_id:
        place_keys.revoke(db, scene_id=run.scene_id, key_id=run.key_id)
    row, key = place_keys.issue(
        db,
        owner_id=run.owner_id,
        scene_id=run.scene_id,
        label="Modeling run",
        ttl=timedelta(hours=settings.agent_machine_max_hours) + FINAL_SAVE,
        scopes=["place:read", "model:propose"],
    )
    run.key_id = row.id
    return key


def _spawn(scene_id: UUID, run_id: UUID) -> None:
    if spawn_ours is not None:
        try:
            spawn_ours(scene_id, run_id)
        except Exception:
            log.warning("Runner dispatch failed for %s, still queued", run_id)


def create(
    db: Session,
    settings: Settings,
    scene_id: UUID,
    owner: UUID,
    value: s.RunCreate,
    storage: ObjectStorage,
) -> s.RunCreated:
    # Serialize the allowance across this customer's places, in account deletion order.
    account = db.get(Account, owner, with_for_update=True, populate_existing=True)
    place = db.get(Scene, scene_id, with_for_update=True, populate_existing=True)
    if (
        not account
        or account.deleted_at
        or not place
        or place.deleted_at
        or place.owner_id != owner
    ):
        raise NotFoundError("scene", scene_id)
    if not permitted(db, settings, place.id):
        raise ConflictError("Provider unavailable.", code="provider_disabled")
    route = value.route
    if value.client and route != "computer":
        raise InvalidInputError("Only computer accepts a client")
    consents = _consents(db, place)
    if offered(settings, owner) and route not in consents:
        raise ConflictError("Consent required for this route", code="consent_required")
    for choice in _options(db, settings, place, consents).options:
        if choice.route == route and choice.reason:
            raise ConflictError("Run unavailable", code=choice.reason)
    run = AgentRun(
        id=uuid4(),
        scene_id=scene_id,
        owner_id=owner,
        route=route,
        cap_microusd=settings.agent_run_cap_cents * money.CENT,
        consent_seq=consents[route],
    )
    key = None
    if route == "ours":
        if owner != FOUNDER_ACCOUNT_ID:
            credit = db.scalar(
                _credits(owner)
                .order_by(AgentCredit.expires_at.nulls_last(), AgentCredit.created_at)
                .limit(1)
                .with_for_update()
            )
            if not credit:
                raise ConflictError("Build credit required", code="plan_required")
            credit.state = "held"
            run.credit_id = credit.id
    else:
        key = _issue(db, run, settings)
        run.started_at = utcnow()
        run.status = "running" if route == "computer" else "starting"
    db.add(run)
    try:
        if settings.rights and route == "ours":
            db.flush()
            actor = db.info.get("audit") or {}
            if actor.get("actor_kind") == "person":
                authorize_stage(db, settings, run, actor.get("actor_id"))
        if route == "claude":
            db.flush()
            money.reserve_machine(db, settings, run)
        db.commit()
    except ConflictError:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            == "uq_agent_runs_live"
        ):
            raise ConflictError("A run is already live", code="run_live") from exc
        raise
    if route == "ours":
        _spawn(scene_id, run.id)
    elif route == "claude":
        assert key and machines
        previous = db.scalar(
            select(AgentRun.save_key)
            .where(
                AgentRun.scene_id == scene_id, AgentRun.route == route, AgentRun.status == "paused"
            )
            .order_by(AgentRun.ended_at.desc())
            .limit(1)
        )
        # The restore input belongs to the previous run. Never flush it over a
        # save already made by the new machine while it is starting.
        db.expunge(run)
        db.commit()
        try:
            if _saved(storage, previous):
                run.save_key = previous
            sandbox = machines.start_machine(
                run,
                settings=settings,
                place_key=key,
                worldops_url=settings.public_api_base.rstrip("/") + "/api/v1/mcp",
                storage=storage,
            )
        except Exception:
            run = locked(db, scene_id, run.id)
            if run.status in LIVE_STATUSES:
                finish(db, run, "failed", "machine_lost")
            db.commit()
            raise ConflictError("Machine unavailable", code="machine_lost") from None
        run = locked(db, scene_id, run.id)
        run.sandbox_id = sandbox
        if run.status in LIVE_STATUSES:
            run.status = "running"
        else:
            _after_commit(db, run)
        db.commit()
    return s.RunCreated(run=read(db, run, storage), place_key=key if route == "computer" else None)


def claim(db: Session, settings: Settings, run: AgentRun) -> s.RunClaimed:
    if run.route != "ours" or run.status != "queued":
        raise ConflictError("Run is not queued", code=run.reason or "not_ready")
    check_enabled(db, settings, run)
    check_start(db, run)
    key = _issue(db, run, settings)
    run.status = "starting"
    run.heartbeat_at = utcnow()
    db.commit()
    return s.RunClaimed(place_key=key)


def _kill(db: Session, scene_id: UUID, run_id: UUID, sandbox: str) -> None:
    if machines is None:
        return
    try:
        machines.stop_machine(sandbox)
        stopped = utcnow()
        with Session(db.get_bind()) as cleanup:
            run = locked(cleanup, scene_id, run_id)
            if run.sandbox_id == sandbox:
                money.bill_stop_delay(cleanup, run, stopped)
                run.sandbox_id = None
                cleanup.commit()
    except NotFoundError:
        return
    except Exception:
        log.warning("Sandbox cleanup pending for %s", run_id)


def _committed(db: Session) -> None:
    if not db.in_nested_transaction():
        db.info["committed_kills"], db.info["agent_kills"] = db.info["agent_kills"], []


def _released(db: Session, transaction: SessionTransaction) -> None:
    # Release our connection before cleanup needs one, even with a pool of one.
    if transaction.parent is None:
        for scene_id, run_id, sandbox in db.info.pop("committed_kills", []):
            _kill(db, scene_id, run_id, sandbox)


def _rolled_back(db: Session) -> None:
    db.info["agent_kills"] = []


def _after_commit(db: Session, run: AgentRun) -> None:
    if not run.sandbox_id:
        return
    # Deletion and consent withdrawal own the outer transaction. Never kill on rollback.
    if "agent_kills" not in db.info:
        db.info["agent_kills"] = []
        event.listen(db, "after_commit", _committed)
        event.listen(db, "after_transaction_end", _released)
        event.listen(db, "after_rollback", _rolled_back)
    db.info["agent_kills"].append((run.scene_id, run.id, run.sandbox_id))


def finish(db: Session, run: AgentRun, status: str, reason: str | None) -> None:
    if run.status not in LIVE_STATUSES:
        return
    run.status, run.reason, run.ended_at = status, reason, utcnow()
    if run.route == "claude":
        # A failed launch without a sandbox or a beat used no machine time.
        failed_launch = reason == "machine_lost" and not run.sandbox_id and not run.heartbeat_at
        end = run.started_at if failed_launch and run.started_at else run.ended_at
        money.bill_machine(db, run, end, final=True)
    if run.key_id:
        place_keys.revoke(db, scene_id=run.scene_id, key_id=run.key_id)
    if run.credit_id:
        credit = db.get(AgentCredit, run.credit_id, with_for_update=True, populate_existing=True)
        if credit and credit.state != "revoked":
            if reason == "cap_reached":
                credit.state = "spent"
            elif credit.state == "held" or (
                reason in ("machine_lost", "provider_error", "refusal", "daily_cap")
                and run.last_version is None
            ):
                credit.state = "available"
    _after_commit(db, run)


def cancel_place(db: Session, scene_id: UUID) -> None:
    for row in db.scalars(
        select(AgentRun)
        .where(AgentRun.scene_id == scene_id, AgentRun.status.in_(LIVE_STATUSES))
        .with_for_update()
        .execution_options(populate_existing=True)
    ):
        finish(db, row, "cancelled", "agent_disabled")


def _start_expired(run: AgentRun) -> bool:
    return (
        run.route == "ours"
        and run.started_at is None
        and utcnow() - run.created_at >= START_TIMEOUT
    )


def check_enabled(db: Session, settings: Settings, run: AgentRun) -> None:
    place = db.get(Scene, run.scene_id)
    if (
        not place
        or place.deleted_at
        or not place.agent_enabled
        or not permitted(db, settings, run.scene_id)
        or not offered(settings, run.owner_id)
    ):
        finish(db, run, "cancelled", "agent_disabled")
        db.commit()
        raise ConflictError("Agent disabled", code="agent_disabled")


def check_start(db: Session, run: AgentRun) -> None:
    if _start_expired(run):
        finish(db, run, "failed", "machine_lost")
        db.commit()
        raise ConflictError("Runner did not start in time", code="machine_lost")


def for_key(db: Session, grant: PlaceGrant, *, optional: bool = False) -> AgentRun | None:
    run_id = db.scalar(select(AgentRun.id).where(AgentRun.key_id == grant.key_id))
    if run_id is None and not optional:
        raise NotFoundError("run", "for key", code="no_run")
    run = locked(db, grant.scene_id, run_id) if run_id else None
    if db.info.get("run_key"):
        active = place_keys.run_key(db, grant.key_id)
    else:
        key = db.get(PlaceKey, grant.key_id, populate_existing=True)
        active = bool(key and not key.revoked_at and key.expires_at > utcnow())
    if not active or (run and (run.key_id != grant.key_id or run.status not in LIVE_STATUSES)):
        raise UnauthorizedError("Run key expired")
    return run


def keep_version(db: Session, grant: PlaceGrant, version: int) -> None:
    # The judge ran outside the place lock. Fence cancellation and key rotation, and
    # commit the kept version with the model so a simultaneous failure can't refund it.
    try:
        run = for_key(db, grant)
    except (NotFoundError, UnauthorizedError) as exc:
        raise ConflictError("The run ended during judging", code="cancelled") from exc
    assert run
    run.first_version = run.first_version or version
    run.last_version = version


def reserve(
    db: Session, settings: Settings, run: AgentRun, request: s.ChargeReserve
) -> s.ChargeReserved:
    check_enabled(db, settings, run)
    if request.provider == "openai" and not openai_allowed(db, settings, run):
        raise ConflictError("OpenAI consent required.", code="consent_required")
    answer = money.reserve(db, settings, run, request)
    db.commit()
    return answer


def heartbeat(db: Session, settings: Settings, run: AgentRun, value: s.RunBeat) -> None:
    now = utcnow()
    if run.route != "ours" and value.state in ("paused", "done"):
        finish(db, run, value.state, value.reason)
        return
    if run.route == "claude" and money.bill_machine(db, run, now, final=False):
        try:
            money.reserve_machine(db, settings, run)
        except ConflictError as exc:
            if exc.code not in ("cap_reached", "daily_cap"):
                raise
            finish(db, run, "done", exc.code)
            return
    run.heartbeat_at = now


def sweep(db: Session, settings: Settings) -> None:
    """One pass. Claim each retry under the run lock before dispatching it."""
    db.execute(
        update(AgentCredit)
        .where(
            AgentCredit.state == "held",
            ~select(AgentRun.id)
            .where(AgentRun.credit_id == AgentCredit.id, AgentRun.status.in_(LIVE_STATUSES))
            .exists(),
        )
        .values(state="available")
    )
    work = db.execute(
        select(AgentRun.scene_id, AgentRun.id).where(
            or_(AgentRun.status.in_(LIVE_STATUSES), AgentRun.sandbox_id.is_not(None))
        )
    ).all()
    db.commit()
    for scene_id, run_id in work:
        dispatch = False
        try:
            run = locked(db, scene_id, run_id)
            place = db.get(Scene, scene_id)
            now = utcnow()
            silent = now - (run.heartbeat_at or run.started_at or run.created_at)
            if run.status not in LIVE_STATUSES:
                _after_commit(db, run)
            elif (
                not place
                or place.deleted_at
                or not place.agent_enabled
                or not permitted(db, settings, run.scene_id)
                or not offered(settings, run.owner_id)
            ):
                finish(db, run, "cancelled", "agent_disabled")
            elif _start_expired(run) or (run.route == "claude" and silent >= BEAT_GRACE):
                finish(db, run, "failed", "machine_lost")
            elif now - run.created_at >= timedelta(hours=settings.agent_machine_max_hours):
                finish(db, run, "done", "max_age")
            elif run.route == "ours" and run.started_at is None and silent >= timedelta(minutes=1):
                if run.key_id:
                    place_keys.revoke(db, scene_id=scene_id, key_id=run.key_id)
                run.status, run.heartbeat_at = "queued", now
                dispatch = True
            elif run.route == "computer":
                key = db.get(PlaceKey, run.key_id, populate_existing=True) if run.key_id else None
                if not key or key.revoked_at:
                    finish(db, run, "cancelled", "cancelled")
                elif key.expires_at <= now:
                    finish(db, run, "done", "max_age")
            elif (
                run.route == "ours"
                and run.started_at
                and silent >= timedelta(minutes=settings.agent_machine_idle_min)
            ):
                finish(db, run, "failed", "machine_lost")
            db.commit()
            if dispatch:
                _spawn(scene_id, run_id)
        except NotFoundError:
            db.rollback()
