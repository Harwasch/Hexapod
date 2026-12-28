"""Real gate, transactions and migrations. Machine, identity, storage and judge are fakes."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.account import Account, PlaceKey
from app.models.agent_consent import AgentConsent
from app.models.agent_run import AgentCharge, AgentCredit, AgentRun
from app.models.base import utcnow
from app.models.scene import Scene
from app.schemas import agent_run as s
from app.services import agent_money as money
from app.services import agent_runs as runs
from app.services import model_edits, place_keys
from app.services.errors import ConflictError
from app.storage import ObjectStorage, S3Storage, get_storage
from tests.modeling_fixtures import box
from tests.test_agent_access import switch
from tests.test_mcp import Agent, place
from tests.test_mcp import judge as judge
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import OPERATOR, World, bearer, fill, make_world, routes
from tests.test_scan_lockdown import locked as locked

KIT = "/api/v1/agent/run"
TOKEN = uuid4().hex
RUNNER = bearer(TOKEN)
MODEL = {
    "kind": "model",
    "provider": "anthropic",
    "model": "claude-opus-5-6",
    "units": {"inputTokens": 4, "outputTokens": 3, "cacheWriteTokens": 1, "cacheReadTokens": 2},
}


class Machines:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.dispatched: list[UUID] = []
        self.killed: list[str] = []
        self.fail = False
        self.links: list[tuple[UUID, UUID]] = []
        self.restores: list[str | None] = []

    def start_machine(
        self,
        run: AgentRun,
        *,
        settings: Settings,
        place_key: str,
        worldops_url: str,
        storage: ObjectStorage,
    ) -> str:
        assert run.route == "claude" and run.status == "starting"
        assert settings is get_settings()
        assert worldops_url == "https://api.invalid/api/v1/mcp"
        self.restores.append(run.save_key)
        self.keys.append(place_key)
        return str(run.id)

    def terminal_link(self, run: AgentRun, *, owner_id: UUID) -> str:
        self.links.append((run.id, owner_id))
        return "https://machine.invalid/" + str(run.id)

    def stop_machine(self, sandbox_id: str) -> None:
        if self.fail:
            raise RuntimeError
        self.killed.append(sandbox_id)

    def spawn(self, scene_id: UUID, run_id: UUID) -> None:
        self.dispatched.append(run_id)


@pytest.fixture
def machines(monkeypatch: pytest.MonkeyPatch) -> Machines:
    fake = Machines()
    monkeypatch.setattr(runs, "machines", fake)
    monkeypatch.setattr(runs, "spawn_ours", fake.spawn)
    monkeypatch.setattr(get_settings(), "agent_customers", "on")
    monkeypatch.setattr(get_settings(), "public_api_base", "https://api.invalid/")
    monkeypatch.setattr(
        get_settings(),
        "agent_runner_key_sha256",
        hashlib.sha256(TOKEN.encode()).hexdigest(),
    )
    return fake


def consent(client: TestClient, base: str, headers: dict[str, str], route: str) -> None:
    client.put(
        base + "/enabled", headers=headers, json={"enabled": True, "route": route, "textVersion": 1}
    ).raise_for_status()


@pytest.fixture
def world(locked: TestClient, db: Session, machines: Machines) -> World:
    w = make_world(locked, db)
    for route in ("ours", "computer", "claude"):
        consent(locked, root(w), w.alice, route)
    return w


def root(w: World) -> str:
    return f"/api/v1/scenes/{w.place}/agent"


def start(client: TestClient, w: World, route: str) -> tuple[str, Any]:
    path = root(w) + "/runs"
    res = client.post(path, headers=w.alice, json={"route": route})
    assert res.is_success, res.text
    assert res.headers["cache-control"] == "no-store"
    return path + "/" + res.json()["run"]["id"], res.json()["placeKey"]


def grant(db: Session, w: World) -> AgentCredit:
    credit = AgentCredit(owner_id=w.alice_id, source="grant", reference=uuid4().hex)
    db.add(credit)
    db.commit()
    return credit


def test_walk_all_routes(
    locked: TestClient, world: World, db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    w = world
    first, cancelled = start(locked, w, "computer")
    assert locked.delete(first, headers=w.alice).is_success
    path, key = start(locked, w, "computer")
    stale, raw = place_keys.issue(
        db, owner_id=w.alice_id, scene_id=UUID(w.place), label="manual", scopes=["place:read"]
    )
    db.commit()
    for method, tail in (("GET", ""), ("POST", "/beat"), ("POST", "/save")):
        res = locked.request(method, KIT + tail, headers=bearer(raw), json={})
        assert res.status_code == 404 and res.json()["code"] == "no_run"
    stale.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    walked = 0
    for method, template, route in routes(locked):
        if "agent-runs" not in getattr(route, "tags", []):
            continue
        url = fill(template, {"scene_id": w.place, "run_id": path.split("/")[-1]})
        for headers in (w.bob, bearer(raw), bearer(cancelled), {}):
            code = locked.request(method, url, headers=headers, json={}).status_code
            assert code in ((403, 404) if headers == w.bob else (401,)), (method, url, code)
        if not url.startswith(KIT):
            assert locked.request(method, url, headers=bearer(key), json={}).status_code == 403
        if not url.endswith(("/charges", "/claim", "/state")) and "/charges/" not in url:
            assert locked.request(method, url, headers=RUNNER, json={}).status_code == 403
        walked += 1
    assert walked == 13
    for url in ("/api/v1/me", f"/api/v1/scenes/{w.place}/snapshot"):
        assert locked.get(url, headers=RUNNER).status_code == 403
    with capsys.disabled():
        print(f"\nWalked {walked} agent run routes for each denied caller")  # noqa: T201


def test_own_plans(
    locked: TestClient,
    world: World,
    machines: Machines,
    monkeypatch: pytest.MonkeyPatch,
    storage: S3Storage,
) -> None:
    w = world
    locked.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    monkeypatch.setattr(get_settings(), "agent_own_ai_runs_per_month", 1)
    options = locked.get(root(w) + "/options", headers=w.alice).json()["options"]
    assert [v["left"] for v in options] == [0, 1, 1]
    assert options[0]["reason"] == "plan_required"

    def blocked(route: str, code: str) -> None:
        res = locked.post(root(w) + "/runs", headers=w.alice, json={"route": route})
        assert res.status_code == 409 and res.json()["code"] == code

    blocked("ours", "plan_required")
    path, key = start(locked, w, "computer")
    blocked("claude", "run_live")
    for url, headers in ((root(w) + "/runs", w.alice), (path, w.alice), (KIT, bearer(key))):
        res = locked.get(url, headers=headers)
        assert res.is_success and key not in res.text and "placeKey" not in res.text
    assert locked.post(path + "/terminal", headers=w.alice).status_code == 409
    assert (
        locked.post(KIT + "/save", headers=bearer(key), json={"sizeBytes": 200_000_001}).status_code
        == 422
    )
    upload = locked.post(KIT + "/save", headers=bearer(key), json={"sizeBytes": 200_000_000}).json()
    assert "content-length" in parse_qs(urlsplit(upload["url"]).query)["X-Amz-SignedHeaders"][0]
    assert locked.get(path, headers=w.alice).json()["saved"] is False
    storage.put_object(
        f"places/{w.place}/agent/work/{path.split('/')[-1]}", b"work", "application/octet-stream"
    )
    assert locked.get(path, headers=w.alice).json()["saved"] is True
    assert locked.delete(path, headers=w.alice).json()["status"] == "cancelled"
    path, key = start(locked, w, "claude")
    assert key is None
    terminal = locked.post(path + "/terminal", headers=w.alice)
    assert terminal.headers["cache-control"] == "no-store"
    assert terminal.json()["url"].endswith(path.split("/")[-1])
    assert machines.links == [(UUID(path.split("/")[-1]), w.alice_id)]
    assert (
        locked.post(
            path + "/charges", headers=RUNNER, json={**MODEL, "id": uuid4().hex}
        ).status_code
        == 422
    )
    result = locked.post(
        KIT + "/beat",
        headers=bearer(machines.keys[-1]),
        json={"state": "paused", "reason": "plan_limit"},
    )
    assert result.json() == {"stop": True, "reason": "plan_limit"}
    assert machines.killed == [path.split("/")[-1]]
    blocked("computer", "allowance_used")
    blocked("claude", "allowance_used")


def test_rollout(locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world
    founder = f"/api/v1/scenes/{w.founder_place}/agent/runs"
    consent(locked, founder.removesuffix("/runs"), OPERATOR, "ours")
    for flag in ("off", "owner"):
        monkeypatch.setattr(get_settings(), "agent_customers", flag)
        assert (
            locked.post(root(w) + "/runs", headers=w.alice, json={"route": "computer"}).json()[
                "code"
            ]
            == "not_offered"
        )
        answer = locked.post(founder, headers=OPERATOR, json={"route": "ours"})
        if flag == "off":
            assert answer.json()["code"] == "not_offered"
        else:
            assert answer.json()["run"]["status"] == "queued"


def test_ours_waits_for_the_runner_key(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "agent_runner_key_sha256", "")
    options = locked.get(root(world) + "/options", headers=world.alice).json()["options"]
    reasons = {o["route"]: o["reason"] for o in options}
    assert reasons["claude"] is None and reasons["computer"] is None
    assert reasons["ours"] in ("not_ready", "plan_required")
    founder = f"/api/v1/scenes/{world.founder_place}/agent"
    options = locked.get(founder + "/options", headers=OPERATOR).json()["options"]
    assert {o["route"]: o["reason"] for o in options}["ours"] == "not_ready"


@pytest.mark.parametrize(
    ("reason", "kept", "final"),
    [
        ("machine_lost", False, "available"),
        ("refusal", False, "available"),
        ("refusal", True, "spent"),
        ("provider_error", False, "available"),
        ("provider_error", True, "spent"),
        ("daily_cap", False, "available"),
        ("daily_cap", True, "spent"),
        ("cap_reached", False, "spent"),
    ],
)
def test_our_run(
    locked: TestClient,
    world: World,
    db: Session,
    machines: Machines,
    reason: str,
    kept: bool,
    final: str,
) -> None:
    credit = grant(db, world)
    path, key = start(locked, world, "ours")
    db.refresh(credit)
    assert key is None and credit.state == "held"
    assert machines.dispatched == [UUID(path.split("/")[-1])]
    key = locked.post(path + "/claim", headers=RUNNER).json()["placeKey"]
    assert locked.post(path + "/claim", headers=RUNNER).status_code == 409
    assert (
        locked.post(KIT + "/beat", headers=bearer(key), json={"state": "paused"}).json()["stop"]
        is False
    )
    assert locked.get(path, headers=world.alice).json()["status"] == "starting"
    assert locked.post(
        path + "/state", headers=RUNNER, json={"status": "running", "sandboxId": "box"}
    ).is_success
    charge = path + "/charges"
    body = {**MODEL, "id": str(uuid4())}
    for _ in range(2):
        assert locked.post(charge, headers=RUNNER, json=body).json()["reservedMicrousd"] == 82
    assert locked.post(charge, headers=RUNNER, json={**body, "model": "unknown"}).status_code == 422
    assert locked.post(charge, headers=RUNNER, json={**body, "amount": 1}).status_code == 422
    settle = charge + "/" + str(body["id"])
    assert locked.patch(settle, headers=RUNNER, json={"unknown": True}).status_code == 204
    assert locked.get(path, headers=world.alice).json()["spentMicrousd"] == 82
    db.refresh(credit)
    assert credit.state == "held"
    for _ in range(2):
        assert locked.patch(
            settle, headers=RUNNER, json={"units": {"inputTokens": 20, "outputTokens": 1}}
        ).is_success
    assert locked.get(path, headers=world.alice).json()["spentMicrousd"] == 100
    db.refresh(credit)
    assert credit.state == "spent"
    if kept:
        run = db.scalars(select(AgentRun)).one()
        run.last_version = 2
        db.commit()
    assert locked.post(
        path + "/state", headers=RUNNER, json={"status": "failed", "reason": reason}
    ).is_success
    db.refresh(credit)
    assert credit.state == final
    assert machines.killed == ["box"]
    assert locked.get(KIT, headers=bearer(key)).status_code == 401


@pytest.mark.parametrize("cap", ["cap_reached", "daily_cap"])
def test_parallel_reservations(engine: Engine, db: Session, cap: str) -> None:
    settings = Settings(agent_customers="on", agent_daily_cap_cents=1 if cap == "daily_cap" else 2)
    targets = []
    for _ in range(4 if cap == "daily_cap" else 1):
        owner = Account()
        db.add(owner)
        db.flush()
        scene = Scene(owner_id=owner.id, name="Desk", agent_enabled=True)
        db.add(scene)
        db.flush()
        row = AgentRun(
            owner_id=owner.id,
            scene_id=scene.id,
            route="ours",
            status="running",
            cap_microusd=10_000 if cap == "cap_reached" else 20_000,
        )
        db.add(row)
        db.flush()
        targets.append((scene.id, row.id))
    # Leave exactly 20 micro-dollars. Each competing call costs one after rounding.
    db.add(
        AgentCharge(
            scene_id=scene.id,
            run_id=row.id,
            kind="machine",
            provider="modal",
            reserved_microusd=9980,
        )
    )
    db.commit()
    barrier = Barrier(4)

    def race(index: int) -> list[str | None]:
        result: list[str | None] = []
        with Session(engine, expire_on_commit=False) as worker:
            barrier.wait(timeout=10)
            for _ in range(20):
                request = s.ChargeReserve(
                    id=uuid4(),
                    kind="model",
                    model="claude-opus-5-6",
                    provider="anthropic",
                    units=s.ModelUnits(input_tokens=0, cache_read_tokens=1, output_tokens=0),
                )
                try:
                    receipt = runs.reserve(
                        worker,
                        settings,
                        runs.locked(worker, *targets[index % len(targets)]),
                        request,
                    )
                    assert receipt.reserved_microusd == 1
                    result.append("ok")
                except ConflictError as exc:
                    worker.rollback()
                    result.append(exc.code)
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [r for group in pool.map(race, range(4)) for r in group]
    assert results.count("ok") == 20 and results.count(cap) == 60
    assert sum(money.spent(db, rid) for _, rid in targets) == 10_000
    assert money.daily_left(db, settings) == settings.agent_daily_cap_cents * money.CENT - 10_000


@pytest.mark.parametrize("action", ["disable", "delete", "close", "sweep"])
def test_revocation_survives_machine_failure(
    locked: TestClient, world: World, db: Session, machines: Machines, action: str
) -> None:
    path, _ = start(locked, world, "claude")
    rid = UUID(path.split("/")[-1])
    machines.fail = True
    if action == "disable":
        assert switch(locked, world.place, world.alice, False).is_success
    elif action == "delete":
        assert locked.delete("/api/v1/places/" + world.place, headers=world.alice).is_success
    elif action == "close":
        assert locked.delete("/api/v1/me", headers=world.alice).is_success
    else:
        scene = db.get_one(Scene, UUID(world.place))
        scene.deleted_at = utcnow()
        db.commit()
        runs.sweep(db, get_settings())
    assert locked.get(KIT, headers=bearer(machines.keys[0])).status_code == 401
    row = db.get_one(AgentRun, rid)
    assert (row.status, row.sandbox_id) == ("cancelled", str(rid))
    machines.fail = False
    runs.sweep(db, get_settings())
    runs.sweep(db, get_settings())
    assert machines.killed == [str(rid)]


def test_queued_retry_and_vanished_credit(
    locked: TestClient, world: World, db: Session, machines: Machines
) -> None:
    credit = grant(db, world)
    path, _ = start(locked, world, "ours")
    row = db.scalars(select(AgentRun)).one()
    row.created_at = utcnow() - timedelta(minutes=3)
    db.commit()
    runs.sweep(db, get_settings())
    assert machines.dispatched == [row.id, row.id]
    key = locked.post(path + "/claim", headers=RUNNER).json()["placeKey"]
    db.refresh(row)
    row.heartbeat_at = utcnow() - timedelta(minutes=2)
    db.commit()
    runs.sweep(db, get_settings())
    assert locked.get(KIT, headers=bearer(key)).status_code == 401
    assert locked.post(path + "/claim", headers=RUNNER).json()["placeKey"] != key
    machine = {
        "id": uuid4().hex,
        "kind": "machine",
        "provider": "modal",
        "units": {"coreSeconds": 1, "gibSeconds": 2},
    }
    res = locked.post(path + "/charges", headers=RUNNER, json=machine)
    assert res.json()["reservedMicrousd"] == 53
    db.execute(delete(Scene).where(Scene.id == UUID(world.place)))
    db.commit()
    runs.sweep(db, get_settings())
    db.refresh(credit)
    assert credit.state == "available"
    bill = db.scalars(select(AgentCharge)).one()
    assert bill.scene_id is bill.run_id is None
    assert (
        money.daily_left(db, get_settings())
        == get_settings().agent_daily_cap_cents * money.CENT - 53
    )


def test_release_and_cap(locked: TestClient, world: World, db: Session) -> None:
    credit = grant(db, world)
    path, _ = start(locked, world, "ours")
    assert locked.delete(path, headers=world.alice).is_success
    db.refresh(credit)
    assert credit.state == "available"
    path, _ = start(locked, world, "ours")
    key = locked.post(path + "/claim", headers=RUNNER).json()["placeKey"]
    body = {**MODEL, "id": uuid4().hex, "units": {"inputTokens": 2_000_000, "outputTokens": 1}}
    refusal = locked.post(path + "/charges", headers=RUNNER, json=body)
    assert refusal.status_code == 409 and refusal.json()["code"] == "cap_reached"
    db.refresh(credit)
    assert credit.state == "held"
    assert locked.get(KIT, headers=bearer(key)).is_success
    assert locked.post(
        path + "/charges", headers=RUNNER, json={**MODEL, "id": body["id"]}
    ).is_success
    assert locked.post(
        path + "/state", headers=RUNNER, json={"status": "done", "reason": "cap_reached"}
    ).is_success
    db.refresh(credit)
    assert credit.state == "spent"


def test_delete_returns_held_credit(locked: TestClient, world: World, db: Session) -> None:
    credit = grant(db, world)
    start(locked, world, "ours")
    assert locked.delete("/api/v1/places/" + world.place, headers=world.alice).is_success
    db.refresh(credit)
    assert credit.state == "available"


def computer_agent(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> Agent:
    scene, _, _, _ = place(client, db)
    monkeypatch.setattr(get_settings(), "api_write_token", "operator-write-token")
    consent(client, scene + "/agent", OPERATOR, "computer")
    result = client.post(scene + "/agent/runs", headers=OPERATOR, json={"route": "computer"}).json()
    return Agent(client, result["placeKey"])


def test_judge_counts_on_both_budgets(
    client: TestClient, db: Session, judge: Any, machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "agent_run_cap_cents", 10)
    monkeypatch.setattr(get_settings(), "agent_judge_cents", 10)
    agent = computer_agent(client, db, monkeypatch)
    assert agent.ok("propose_model", objects=[box("lamp")])["committed"]
    row = db.scalars(select(AgentRun)).one()
    assert row.first_version == row.last_version == 1
    bill = db.scalars(select(AgentCharge)).one()
    assert (bill.kind, bill.state, bill.actual_microusd) == ("judge", "settled", 100_000)
    assert agent.refused("propose_model", objects=[box("lamp")])["code"] == "cap_reached"
    assert len(judge.requests) == 1
    assert agent.ok("place_summary")["budget"]["reservedCents"] == judge.cents


def test_cancel_during_judging(
    client: TestClient,
    db: Session,
    judge: Any,
    machines: Machines,
    monkeypatch: pytest.MonkeyPatch,
    engine: Engine,
) -> None:
    agent = computer_agent(client, db, monkeypatch)
    evaluate = judge.evaluate

    def cancel(request: Any) -> Any:
        with Session(engine) as other:
            row = other.scalars(select(AgentRun).with_for_update()).one()
            runs.finish(other, row, "cancelled", "cancelled")
            other.commit()
        return evaluate(request)

    monkeypatch.setattr(judge, "evaluate", cancel)
    proposal = agent.ok("propose_model", objects=[box("lamp")])
    assert not proposal["committed"]
    db.expire_all()
    row = db.scalars(select(AgentRun)).one()
    assert row.status == "cancelled" and row.last_version is None
    assert db.scalars(select(AgentCharge)).one().state == "settled"


def test_astra_long_context_and_rounding() -> None:
    settings = Settings()

    def cost(cached: int) -> int:
        units = s.ModelUnits(input_tokens=270_000, cache_read_tokens=cached, output_tokens=2)
        return money.price(settings, "model", "openai", "gpt-6.3-astra", units)

    assert cost(2000) == 2_160_880
    assert cost(2001) == 4_321_721


def test_done_is_ignored_for_ours(locked: TestClient, world: World, db: Session) -> None:
    grant(db, world)
    path, _ = start(locked, world, "ours")
    key = locked.post(path + "/claim", headers=RUNNER).json()["placeKey"]
    answer = locked.post(KIT + "/beat", headers=bearer(key), json={"state": "done"})
    assert answer.json() == {"stop": False, "reason": None}
    assert locked.get(KIT, headers=bearer(key)).json()["status"] == "starting"


def test_hosted_key_and_done(
    locked: TestClient,
    world: World,
    machines: Machines,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    storage: S3Storage,
) -> None:
    locked.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    monkeypatch.setattr(get_settings(), "agent_machine_max_hours", 2)
    path, _ = start(locked, world, "claude")
    row = db.scalars(select(AgentRun)).one()
    row.first_version = row.last_version = 3
    db.commit()
    headers = bearer(machines.keys[0])
    # The final PUT never arrives.
    locked.post(KIT + "/save", headers=headers, json={"sizeBytes": 4}).raise_for_status()
    answer = locked.post(KIT + "/beat", headers=headers, json={"state": "done"})
    assert answer.json() == {"stop": True, "reason": None}
    assert locked.get(KIT, headers=headers).status_code == 401
    detail = locked.get(path, headers=world.alice).json()
    assert (detail["status"], detail["saved"], detail["lastVersion"]) == ("done", False, 3)
    assert machines.killed == [str(row.id)]
    key = db.scalars(select(PlaceKey).where(PlaceKey.id == row.key_id)).one()
    assert key.expires_at - key.created_at == timedelta(hours=2, seconds=60)


def test_machine_beat_accounting(
    locked: TestClient,
    world: World,
    machines: Machines,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = utcnow()
    monkeypatch.setattr(runs, "utcnow", lambda: now)
    path, _ = start(locked, world, "claude")
    headers = bearer(machines.keys[0])
    assert locked.get(path, headers=world.alice).json()["spentMicrousd"] == 3966
    now += timedelta(seconds=12)
    for _ in range(2):
        assert (
            locked.post(KIT + "/beat", headers=headers, json={"state": "running"}).json()["stop"]
            is False
        )
    assert locked.get(path, headers=world.alice).json()["spentMicrousd"] == 1587 + 3966
    bills = list(db.scalars(select(AgentCharge)))
    assert len(bills) == 2
    (actual,) = [b for b in bills if b.state == "settled"]
    assert actual.units["actual"] == {"coreSeconds": 24, "gibSeconds": 96}
    now += timedelta(seconds=5)
    assert locked.post(KIT + "/beat", headers=headers, json={"state": "done"}).json()["stop"]
    assert locked.get(path, headers=world.alice).json()["spentMicrousd"] == 1587 + 661


@pytest.mark.parametrize("reason", ["daily_cap", "cap_reached"])
def test_machine_stop_at_cap(
    locked: TestClient,
    world: World,
    machines: Machines,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    now = utcnow()
    monkeypatch.setattr(runs, "utcnow", lambda: now)
    monkeypatch.setattr(
        get_settings(),
        "agent_daily_cap_cents" if reason == "daily_cap" else "agent_run_cap_cents",
        1,
    )
    path, _ = start(locked, world, "claude")
    headers = bearer(machines.keys[0])
    now += timedelta(seconds=30)
    assert not locked.post(KIT + "/beat", headers=headers, json={"state": "running"}).json()["stop"]
    now += timedelta(seconds=30)
    assert locked.post(KIT + "/beat", headers=headers, json={"state": "running"}).json() == {
        "stop": True,
        "reason": reason,
    }
    assert locked.get(KIT, headers=headers).status_code == 401
    assert machines.killed == [path.split("/")[-1]]
    assert locked.get(path, headers=world.alice).json()["spentMicrousd"] == 7932


def test_lost_machine_billed_through_sweep(
    locked: TestClient,
    world: World,
    machines: Machines,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = utcnow()
    monkeypatch.setattr(runs, "utcnow", lambda: now)
    path, _ = start(locked, world, "claude")
    now += timedelta(seconds=30)
    headers = bearer(machines.keys[0])
    assert locked.post(KIT + "/beat", headers=headers, json={"state": "running"}).is_success
    now += timedelta(minutes=16)
    runs.sweep(db, get_settings())
    runs.sweep(db, get_settings())
    data = locked.get(path, headers=world.alice).json()
    assert (data["status"], data["reason"]) == ("failed", "machine_lost")
    assert data["spentMicrousd"] == 3966 + 126912
    assert locked.get(KIT, headers=headers).status_code == 401
    assert machines.killed == [path.split("/")[-1]]


def test_key_covers_final_save(locked: TestClient, world: World, db: Session) -> None:
    start(locked, world, "claude")
    key = db.scalars(select(PlaceKey).join(AgentRun, AgentRun.key_id == PlaceKey.id)).one()
    assert key.expires_at - key.created_at == timedelta(
        hours=get_settings().agent_machine_max_hours, seconds=60
    )


def test_no_start_without_first_stretch(
    locked: TestClient,
    world: World,
    db: Session,
    machines: Machines,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "agent_daily_cap_cents", 1)
    db.add(AgentCharge(kind="judge", provider="modal", reserved_microusd=6035))
    db.commit()
    options = locked.get(root(world) + "/options", headers=world.alice).json()["options"]
    assert next(o for o in options if o["route"] == "claude")["reason"] == "daily_cap"
    response = locked.post(root(world) + "/runs", headers=world.alice, json={"route": "claude"})
    assert response.status_code == 409 and response.json()["code"] == "daily_cap"
    assert not machines.keys and not db.scalar(select(AgentRun.id))


def test_hosted_restore(
    locked: TestClient, world: World, db: Session, machines: Machines, storage: S3Storage
) -> None:
    locked.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    path, _ = start(locked, world, "claude")
    headers = bearer(machines.keys[-1])
    locked.post(KIT + "/save", headers=headers, json={"sizeBytes": 4}).raise_for_status()
    saved = f"places/{world.place}/agent/work/{path.split('/')[-1]}"
    storage.put_object(saved, b"work", "application/octet-stream")
    locked.post(
        KIT + "/beat", headers=headers, json={"state": "paused", "reason": "plan_limit"}
    ).raise_for_status()
    start(locked, world, "claude")
    assert machines.restores == [None, saved]


def test_hosted_ledger_is_server_owned(
    locked: TestClient, world: World, db: Session, machines: Machines
) -> None:
    path, _ = start(locked, world, "claude")
    charge = db.scalars(select(AgentCharge)).one()
    url = path + "/charges"
    request = {
        "id": str(uuid4()),
        "kind": "machine",
        "provider": "modal",
        "units": {"coreSeconds": 1, "gibSeconds": 1},
    }
    assert locked.post(url, headers=RUNNER, json=request).status_code == 403
    assert (
        locked.patch(url + "/" + str(charge.id), headers=RUNNER, json={"unknown": True}).status_code
        == 403
    )
    db.refresh(charge)
    assert charge.state == "reserved"


def test_lost_machine_bills_until_retry_succeeds(
    locked: TestClient,
    world: World,
    db: Session,
    machines: Machines,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = utcnow()
    monkeypatch.setattr(runs, "utcnow", lambda: now)
    path, _ = start(locked, world, "claude")
    machines.fail = True
    now += timedelta(minutes=16)
    runs.sweep(db, get_settings())
    assert locked.get(KIT, headers=bearer(machines.keys[0])).status_code == 401
    machines.fail = False
    now += timedelta(minutes=1)
    runs.sweep(db, get_settings())
    now += timedelta(minutes=1)
    runs.sweep(db, get_settings())
    assert locked.get(path, headers=world.alice).json()["spentMicrousd"] == 134844
    assert machines.killed == [path.split("/")[-1]]


def test_consent_history(
    locked: TestClient, db: Session, machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = make_world(locked, db)
    base = root(w)

    def choices() -> dict[str, Any]:
        return {
            o["route"]: o for o in locked.get(base + "/options", headers=w.alice).json()["options"]
        }

    def denied() -> None:
        response = locked.post(base + "/runs", headers=w.alice, json={"route": "computer"})
        assert response.status_code == 409 and response.json()["code"] == "consent_required"

    before = choices()
    assert before["computer"]["available"]
    assert all(not o["consented"] and o["consentVersion"] == 1 for o in before.values())
    denied()
    assert switch(locked, w.place, w.alice).is_success
    denied()
    consent(locked, base, w.alice, "claude")
    denied()
    consent(locked, base, w.alice, "computer")
    consent(locked, base, w.alice, "computer")
    seq = db.scalars(
        select(AgentConsent.seq)
        .where(AgentConsent.route == "computer")
        .order_by(AgentConsent.seq.desc())
    ).first()
    assert seq
    consent(locked, base, w.alice, "ours")
    assert switch(locked, w.place, w.alice).is_success
    assert all(o["consented"] for o in choices().values())
    path, _ = start(locked, w, "computer")
    assert db.scalars(select(AgentRun)).one().consent_seq == seq
    assert locked.delete(path, headers=w.alice).is_success
    monkeypatch.setitem(runs.CONSENT_TEXT, "computer", 2)
    assert not choices()["computer"]["consented"]
    denied()
    assert switch(locked, w.place, w.alice, False).is_success
    assert switch(locked, w.place, w.alice).is_success
    assert all(not o["consented"] for o in choices().values())
    denied()


def test_consent_validation(locked: TestClient, db: Session, machines: Machines) -> None:
    w = make_world(locked, db)
    url = root(w) + "/enabled"
    for body in (
        {"enabled": True, "route": "claude"},
        {"enabled": True, "textVersion": 1},
        {"enabled": False, "route": "claude", "textVersion": 1},
    ):
        assert locked.put(url, headers=w.alice, json=body).status_code == 422
    stale = locked.put(
        url, headers=w.alice, json={"enabled": True, "route": "claude", "textVersion": 0}
    )
    assert stale.status_code == 409 and stale.json()["code"] == "consent_required"
    assert not db.scalar(select(AgentConsent.seq).where(AgentConsent.scene_id == UUID(w.place)))


def test_computer_sleep(locked: TestClient, world: World, db: Session) -> None:
    path, key = start(locked, world, "computer")
    row = db.scalars(select(AgentRun)).one()
    Agent(locked, key).ok("place_summary")
    db.refresh(row)
    first = row.heartbeat_at
    assert first
    assert locked.get(KIT, headers=bearer(key)).is_success
    db.refresh(row)
    assert row.heartbeat_at and row.heartbeat_at > first
    row.heartbeat_at = row.started_at = row.created_at = utcnow() - timedelta(hours=3)
    db.commit()
    runs.sweep(db, get_settings())
    assert locked.get(path, headers=world.alice).json()["status"] == "running"
    assert row.key_id
    db.get_one(PlaceKey, row.key_id).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    runs.sweep(db, get_settings())
    assert locked.get(path, headers=world.alice).json()["status"] == "done"


def test_claude_mcp_between_beats(
    locked: TestClient,
    world: World,
    machines: Machines,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = utcnow()
    monkeypatch.setattr(runs, "utcnow", lambda: now)
    monkeypatch.setattr(place_keys, "utcnow", lambda: now)
    start(locked, world, "claude")
    key = machines.keys[0]
    now += timedelta(seconds=10)
    assert locked.post(KIT + "/beat", headers=bearer(key), json={"state": "running"}).is_success
    now += timedelta(seconds=10)
    Agent(locked, key).ok("place_summary")
    assert locked.get(KIT, headers=bearer(key)).is_success
    now += timedelta(seconds=20)
    assert locked.post(KIT + "/beat", headers=bearer(key), json={"state": "running"}).is_success
    charges = db.scalars(
        select(AgentCharge.actual_microusd)
        .where(AgentCharge.state == "settled")
        .order_by(AgentCharge.at)
    )
    assert list(charges) == [1322, 3966]


@pytest.mark.parametrize("claimed", [False, True])
def test_start_deadline(
    locked: TestClient, world: World, db: Session, machines: Machines, claimed: bool
) -> None:
    credit = grant(db, world)
    path, _ = start(locked, world, "ours")
    if claimed:
        locked.post(path + "/claim", headers=RUNNER).raise_for_status()
    row = db.scalars(select(AgentRun)).one()
    row.created_at = utcnow() - timedelta(minutes=30)
    db.commit()
    runs.sweep(db, get_settings())
    db.refresh(row)
    db.refresh(credit)
    assert (row.status, row.reason, credit.state) == ("failed", "machine_lost", "available")
    assert machines.dispatched == [row.id]
    if claimed:
        assert row.key_id and db.get_one(PlaceKey, row.key_id).revoked_at


def test_charge_allowance(
    locked: TestClient, world: World, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "agent_own_ai_runs_per_month", 2)
    for reason, cost in (("machine_lost", 5), ("provider_error", 5), (None, 0), (None, 10)):
        row = AgentRun(
            scene_id=UUID(world.place),
            owner_id=world.alice_id,
            route="computer",
            status="failed" if reason else "done",
            reason=reason,
            cap_microusd=100,
        )
        db.add(row)
        db.flush()
        for _ in range(2):
            db.add(
                AgentCharge(
                    run_id=row.id,
                    scene_id=row.scene_id,
                    kind="judge",
                    provider="modal",
                    reserved_microusd=10,
                    state="settled",
                    actual_microusd=cost,
                )
            )
    db.commit()
    options = locked.get(root(world) + "/options", headers=world.alice).json()["options"]
    assert [o["left"] for o in options] == [0, 1, 1]


def test_founder_unlimited(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "agent_own_ai_runs_per_month", 0)
    base = f"/api/v1/scenes/{world.founder_place}/agent"
    assert switch(locked, world.founder_place, OPERATOR).is_success
    options = locked.get(base + "/options", headers=OPERATOR).json()["options"]
    assert all(o["left"] is None and o["available"] for o in options)
    consent(locked, base, OPERATOR, "computer")
    assert locked.post(base + "/runs", headers=OPERATOR, json={"route": "computer"}).is_success


def test_validation_allows_other_reservations(
    client: TestClient,
    db: Session,
    engine: Engine,
    judge: Any,
    machines: Machines,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = computer_agent(client, db, monkeypatch)
    other_scene = Scene(name="Desk", agent_enabled=True)
    db.add(other_scene)
    db.flush()
    row = AgentRun(
        scene_id=other_scene.id,
        owner_id=other_scene.owner_id,
        route="ours",
        status="running",
        cap_microusd=100,
    )
    db.add(row)
    db.commit()
    carry = model_edits.carry

    def validate(*args: Any, **kwargs: Any) -> Any:
        with Session(engine) as other:
            other.execute(text("SET LOCAL lock_timeout = '1s'"))
            runs.reserve(
                other,
                get_settings(),
                runs.locked(other, other_scene.id, row.id),
                s.ChargeReserve.model_validate({**MODEL, "id": uuid4()}),
            )
        return carry(*args, **kwargs)

    monkeypatch.setattr(model_edits, "carry", validate)
    assert agent.ok("propose_model", objects=[box("lamp")])["committed"]
    assert money.spent(db, row.id) == 82


@pytest.mark.parametrize("exit_at", ["failure", "cancel", "delete"])
def test_claude_early_exit(
    locked: TestClient,
    world: World,
    machines: Machines,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    exit_at: str,
) -> None:
    base = root(world) + "/runs"
    launch = machines.start_machine

    def start_machine(run: AgentRun, **kwargs: Any) -> str:
        sandbox = launch(run, **kwargs)
        if exit_at == "failure":
            raise RuntimeError
        if exit_at == "cancel":
            locked.delete(base + "/" + sandbox, headers=world.alice).raise_for_status()
        return sandbox

    monkeypatch.setattr(machines, "start_machine", start_machine)
    res = locked.post(base, headers=world.alice, json={"route": "claude"})
    if exit_at == "failure":
        assert res.status_code == 409 and res.json()["code"] == "machine_lost"
    else:
        res.raise_for_status()
        if exit_at == "delete":
            locked.delete("/api/v1/places/" + world.place, headers=world.alice).raise_for_status()
    row = db.scalars(select(AgentRun)).one()
    assert row.status == ("failed" if exit_at == "failure" else "cancelled")
    assert machines.killed == ([] if exit_at == "failure" else [str(row.id)])
    assert locked.get(KIT, headers=bearer(machines.keys[0])).status_code == 401
    charges = list(db.scalars(select(AgentCharge)))
    assert charges and all(c.state == "settled" for c in charges)
    if exit_at == "failure":
        assert money.spent(db, row.id) == 0


def test_failed_judge_closes_charge(
    client: TestClient, db: Session, judge: Any, machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_mcp import judge_result_without_samples

    judge.evaluate = lambda request: judge_result_without_samples()
    agent = computer_agent(client, db, monkeypatch)
    answer = agent.refused("propose_model", objects=[box("lamp")])
    assert answer["code"] == "judge_failed"
    bill = db.scalars(select(AgentCharge)).one()
    assert (bill.state, bill.actual_microusd) == (
        "settled",
        get_settings().agent_judge_cents * money.CENT,
    )


@pytest.mark.parametrize("claimed", [False, True])
def test_late_start_before_sweep(
    locked: TestClient, world: World, db: Session, claimed: bool
) -> None:
    credit = grant(db, world)
    path, _ = start(locked, world, "ours")
    if claimed:
        locked.post(path + "/claim", headers=RUNNER).raise_for_status()
    row = db.scalars(select(AgentRun)).one()
    row.created_at = utcnow() - timedelta(minutes=31)
    db.commit()
    res = locked.post(
        path + ("/state" if claimed else "/claim"), headers=RUNNER, json={"status": "running"}
    )
    assert res.status_code == 409 and res.json()["code"] == "machine_lost"
    db.refresh(credit)
    assert credit.state == "available"


def test_judge_timeout_keeps_reservation(
    client: TestClient, db: Session, judge: Any, machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.model_judge import JudgeUnavailableError

    def timed_out(request: Any) -> None:
        raise JudgeUnavailableError("No reply")

    judge.evaluate = timed_out
    agent = computer_agent(client, db, monkeypatch)
    assert agent.refused("propose_model", objects=[box("lamp")])["code"] == "judge_failed"
    bill = db.scalars(select(AgentCharge)).one()
    assert bill.state == "unknown" and bill.actual_microusd is None
    assert (
        bill.run_id
        and money.spent(db, bill.run_id) == get_settings().agent_judge_cents * money.CENT
    )
