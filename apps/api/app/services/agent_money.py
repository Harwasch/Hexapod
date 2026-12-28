"""Price usage and serialize the rolling 24-hour budget across all customers."""

from datetime import timedelta
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.agent_run import LIVE_STATUSES, AgentCharge, AgentCredit, AgentRun
from app.models.base import utcnow
from app.schemas import agent_run as s
from app.services.errors import ConflictError, InvalidInputError, NotFoundError

CENT = 10_000


class Rates(NamedTuple):
    input: int
    write: int
    read: int
    output: int


class ModelPrice(NamedTuple):
    standard: Rates
    long: Rates | None = None


class SandboxPrice(NamedTuple):
    core_second: int
    gib_second: int


# Hundredths of a micro-dollar per unit, Standard tier, default cache durations.
# List prices checked 2026-12-28. Round up once per call, never per token.
# https://platform.claude.com/docs/en/models/opus-5-6/overview
# https://developers.openai.com/api/docs/models/gpt-6.3-astra
# https://modal.com/pricing (Sandboxes, active CPU and memory)
PRICES: dict[tuple[str, str | None], ModelPrice | SandboxPrice] = {
    ("anthropic", "claude-opus-5-6"): ModelPrice(Rates(400, 500, 20, 2000)),
    ("openai", "gpt-6.3-astra"): ModelPrice(
        Rates(800, 1000, 40, 4000), Rates(1600, 2000, 80, 6000)
    ),
    ("modal", None): SandboxPrice(3942, 667),
}


def price(settings: Settings, kind: str, provider: str, model: str | None, units: s.Units) -> int:
    entry = PRICES.get((provider, model))
    if kind == "model" and isinstance(units, s.ModelUnits):
        if not isinstance(entry, ModelPrice):
            raise InvalidInputError("No price for this model")
        context = units.input_tokens + units.cache_write_tokens + units.cache_read_tokens
        rates = entry.long if entry.long and context > 272_000 else entry.standard
        amount = (
            rates.input * units.input_tokens
            + rates.write * units.cache_write_tokens
            + rates.read * units.cache_read_tokens
            + rates.output * units.output_tokens
        )
    elif (
        kind == "machine" and isinstance(units, s.MachineUnits) and isinstance(entry, SandboxPrice)
    ):
        amount = entry.core_second * units.core_seconds + entry.gib_second * units.gib_seconds
    elif kind == "judge" and isinstance(units, s.JudgeUnits) and model is None:
        return settings.agent_judge_cents * CENT
    else:
        raise InvalidInputError("Units or provider do not match this charge")
    return (amount + 99) // 100


COST = func.coalesce(AgentCharge.actual_microusd, AgentCharge.reserved_microusd)


def _total(db: Session, *, run_id: UUID | None = None) -> int:
    where = (
        AgentCharge.run_id == run_id
        if run_id is not None
        else AgentCharge.at >= func.statement_timestamp() - timedelta(hours=24)
    )
    return int(db.scalar(select(func.sum(COST)).where(where)) or 0)


def spent(db: Session, run_id: UUID) -> int:
    return _total(db, run_id=run_id)


def daily_left(db: Session, settings: Settings) -> int:
    return settings.agent_daily_cap_cents * CENT - _total(db)


def _lock_budget(db: Session) -> None:
    # The caller locks the run first. A single transaction lock also covers different
    # owners and overlapping 24h windows, including charges with both foreign keys gone.
    db.execute(text("SELECT pg_advisory_xact_lock(5810337222)"))


def reserve(
    db: Session, settings: Settings, run: AgentRun, request: s.ChargeReserve
) -> s.ChargeReserved:
    if (run.route != "ours" and request.kind == "model") or (
        run.route == "computer" and request.kind == "machine"
    ):
        raise InvalidInputError("This route does not pay for that service")
    if run.status not in ("starting", "running"):
        raise ConflictError("Run is not active", code=run.reason or "not_ready")
    amount = price(settings, request.kind, request.provider, request.model, request.units)
    if not amount:
        raise InvalidInputError("Empty reservation")
    _lock_budget(db)
    remaining = min(run.cap_microusd, settings.agent_run_cap_cents * CENT) - spent(db, run.id)
    daily = daily_left(db, settings)
    units = request.units.model_dump(by_alias=True)
    old = db.get(AgentCharge, request.id)
    if old is not None:
        if (old.run_id, old.kind, old.provider, old.model, old.units.get("reserved")) != (
            run.id,
            request.kind,
            request.provider,
            request.model,
            units,
        ):
            raise ConflictError("Charge id already used")
        amount = old.reserved_microusd
    else:
        if amount > remaining:
            raise ConflictError("Run cap reached", code="cap_reached")
        if amount > daily:
            raise ConflictError("Daily cap reached", code="daily_cap")
        db.add(
            AgentCharge(
                id=request.id,
                at=func.statement_timestamp(),
                run_id=run.id,
                scene_id=run.scene_id,
                kind=request.kind,
                provider=request.provider,
                model=request.model,
                units={"reserved": units},
                reserved_microusd=amount,
            )
        )
        db.flush()
        remaining -= amount
        daily -= amount
    return s.ChargeReserved(
        id=request.id, reserved_microusd=amount, left_microusd=max(0, min(remaining, daily))
    )


def settle(
    db: Session, settings: Settings, run: AgentRun, charge_id: UUID, outcome: s.ChargeSettle
) -> None:
    _lock_budget(db)
    charge = db.get(AgentCharge, charge_id, with_for_update=True, populate_existing=True)
    if charge is None or charge.run_id != run.id:
        raise NotFoundError("charge", charge_id)
    if charge.state == "settled":
        if not outcome.units or charge.units["actual"] != outcome.units.model_dump(by_alias=True):
            raise ConflictError("Already settled")
        return
    if outcome.units is None:
        charge.state = "unknown"
        return
    charge.actual_microusd = price(
        settings, charge.kind, charge.provider, charge.model, outcome.units
    )
    charge.units = {**charge.units, "actual": outcome.units.model_dump(by_alias=True)}
    charge.state = "settled"
    charge.settled_at = utcnow()
    # A late bill still counts, but a returned credit might now belong to another run.
    if charge.kind == "model" and run.credit_id and run.status in LIVE_STATUSES:
        credit = db.get(AgentCredit, run.credit_id, with_for_update=True)
        if credit and credit.state == "held":
            credit.state = "spent"
