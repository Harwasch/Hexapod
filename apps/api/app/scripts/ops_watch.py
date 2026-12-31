"""One externally scheduled check. Inputs and activation are in docs/ACCOUNT_OPERATIONS.md."""

import os
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, NonNegativeInt, PositiveInt, TypeAdapter

type Sender = Callable[[str], None]


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    compute: NonNegativeInt
    storage: NonNegativeInt
    transfer: NonNegativeInt


class Limits(Plan):
    compute: PositiveInt
    storage: PositiveInt
    transfer: PositiveInt


class Counters(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    sampled_at: AwareDatetime
    webhook_failures: NonNegativeInt
    signins: NonNegativeInt
    previous: NonNegativeInt


class Sample(Counters):
    backup_at: AwareDatetime | None
    erase_overdue: NonNegativeInt | None


def usage(read: Callable[[str], dict[str, Any]]) -> Plan:
    project = read("")["project"]
    result = read("/branches")
    branches = result["branches"]
    if not branches or result.get("pagination", {}).get("cursor"):
        raise ValueError("Incomplete storage sample")
    size = TypeAdapter(NonNegativeInt)
    storage = sum(size.validate_python(b["logical_size"], strict=True) for b in branches)
    return Plan(
        compute=project["compute_time_seconds"],
        storage=storage,
        transfer=project["data_transfer_bytes"],
    )


def capacity(plan: Plan, limits: Limits) -> list[str]:
    alerts = []
    for name in ("compute", "storage", "transfer"):
        for percent in (90, 70):
            if getattr(plan, name) * 100 >= getattr(limits, name) * percent:
                alerts.append(f"{name}-{percent}")
                break
    return alerts


def signals(sample: Sample, now: datetime) -> list[str]:
    alerts = []
    if not timedelta() <= now - sample.sampled_at <= timedelta(minutes=15):
        alerts.append("sample-stale")
    if sample.erase_overdue is None:
        alerts.append("erase-unknown")
    elif sample.erase_overdue:
        alerts.append("erase-overdue")
    if sample.backup_at is None or not timedelta() <= now - sample.backup_at <= timedelta(hours=26):
        alerts.append("backup-overdue")
    if sample.webhook_failures:
        alerts.append("webhook-failures")
    if sample.signins >= max(5, 2 * sample.previous):
        alerts.append("sign-in-rise")
    return alerts


def check_plan() -> list[str]:
    project = os.environ["OPS_PROJECT"]
    if not re.fullmatch("[a-zA-Z0-9-]+", project):
        raise ValueError("Invalid project")
    limits = Limits.model_validate_json(os.environ["OPS_PLAN"])

    def read(suffix: str) -> dict[str, Any]:
        response = httpx.get(
            "https://console.neon.tech/api/v2/projects/" + project + suffix,
            headers={"Authorization": "Bearer " + os.environ["OPS_MONITOR_KEY"]},
            timeout=10,
        )
        return dict(response.raise_for_status().json())

    return capacity(usage(read), limits)


def healthy() -> bool:
    response = httpx.get(os.environ["OPS_API"].rstrip("/") + "/api/v1/health/live", timeout=10)
    return response.status_code == 200 and response.json()["status"] == "ok"


def latest() -> Sample:
    return Sample.model_validate_json(Path(os.environ["OPS_SAMPLE"]).read_bytes())


def console(code: str) -> None:
    sys.stderr.write("Teloverse alert " + code + "\n")


def run(
    send: Sender = console,
    probe: Callable[[], bool] = healthy,
    sample: Callable[[], Sample] = latest,
    plan: Callable[[], list[str]] = check_plan,
    now: datetime | None = None,
) -> int:
    if os.getenv("OPS_WATCH") != "true":
        return 0
    alerts = []
    try:
        up = probe()
    except Exception:
        up = False
    if not up:
        alerts.append("api-down")
    try:
        alerts.extend(signals(sample(), now or datetime.now(UTC)))
    except Exception:
        alerts.append("sample-missing")
    try:
        alerts.extend(plan())
    except Exception:
        alerts.append("plan-missing")
    for alert in alerts:
        send(alert)
    return int(bool(alerts))


if __name__ == "__main__":
    sys.exit(run())
