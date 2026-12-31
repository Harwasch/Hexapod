"""The customer MCP server end to end: JSON-RPC over the real app, place keys, fake judge."""

import base64
import json
import time
from threading import BoundedSemaphore
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1 import mcp
from app.config import get_settings
from app.models.agent_step import AgentStep
from app.services import model_proposals
from app.services.model_judge import get_judge
from app.storage import S3Storage, get_storage
from tests.modeling_fixtures import ROOT, FakeJudge, agent_on, box, frames, issue

MCP = "/api/v1/mcp"
TOOLS = {
    "place_summary",
    "list_frames",
    "get_frame",
    "get_photo_mesh",
    "get_current_model",
    "propose_model",
    "get_feedback",
    "log_step",
}


class Agent:
    """A minimal MCP client: what Claude or ChatGPT send, one POST per message."""

    def __init__(self, client: TestClient, key: str) -> None:
        self.client, self.key, self.next = client, key, 0

    def post(self, message: Any, **headers: str) -> Any:
        return self.client.post(
            MCP,
            json=message,
            headers={
                "Authorization": "Bearer " + self.key,
                "Accept": "application/json, text/event-stream",
                **headers,
            },
        )

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next += 1
        response = self.post(
            {"jsonrpc": "2.0", "id": self.next, "method": method, "params": params or {}}
        )
        assert response.status_code == 200, response.text
        if response.headers["content-type"].startswith("text/event-stream"):
            assert params and params["name"] == "propose_model"
            body = json.loads(response.text.split("data: ")[-1])
        else:
            body = response.json()
        assert body["id"] == self.next
        return body  # type: ignore[no-any-return]

    def tool(self, name: str, **arguments: Any) -> dict[str, Any]:
        return self.rpc("tools/call", {"name": name, "arguments": arguments})["result"]  # type: ignore[no-any-return]

    def ok(self, name: str, **arguments: Any) -> Any:
        result = self.tool(name, **arguments)
        assert not result["isError"], result
        return result["structuredContent"]

    def refused(self, name: str, **arguments: Any) -> dict[str, str]:
        result = self.tool(name, **arguments)
        assert result["isError"] and "structuredContent" not in result, result
        return json.loads(result["content"][0]["text"])["error"]  # type: ignore[no-any-return]


@pytest.fixture
def judge(client: TestClient, storage: S3Storage) -> FakeJudge:
    fake = FakeJudge()
    client.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    client.app.dependency_overrides[get_judge] = lambda: fake  # type: ignore[attr-defined]
    return fake


def place(
    client: TestClient, db: Session, *scopes: str
) -> tuple[str, UUID, dict[str, list[str]], str]:
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, scene)
    sid = UUID(scene.rsplit("/", 1)[1])
    sides = frames(client, scene, held=2, train=3)
    key = issue(db, scene_id=sid, scopes=scopes or ("place:read", "model:propose"))
    db.commit()
    return scene, sid, sides, key


def steps(db: Session, sid: UUID) -> list[AgentStep]:
    db.expire_all()
    return list(
        db.scalars(select(AgentStep).where(AgentStep.scene_id == sid).order_by(AgentStep.seq))
    )


def test_session_initialize_list_and_call(
    client: TestClient, db: Session, judge: FakeJudge
) -> None:
    _, sid, _, key = place(client, db)
    agent = Agent(client, key)
    hello = agent.rpc(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    assert hello["result"]["protocolVersion"] == "2025-06-18"
    assert hello["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert "mcp-session-id" not in {
        h.lower() for h in agent.post({"jsonrpc": "2.0", "id": 0, "method": "ping"}).headers
    }
    old = agent.rpc("initialize", {"protocolVersion": "2024-01-01"})
    assert old["result"]["protocolVersion"] == "2025-06-18"
    note = agent.post(
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        **{"MCP-Protocol-Version": "2025-06-18"},
    )
    assert note.status_code == 202 and note.content == b""
    listed = agent.rpc("tools/list")["result"]["tools"]
    assert {t["name"] for t in listed} == TOOLS
    for tool in listed:
        assert tool["inputSchema"]["type"] == "object" and tool["description"]
    summary = agent.ok("place_summary")
    assert summary["place"]["id"] == str(sid) and summary["agentEnabled"] is True
    assert summary["frames"] == {"training": 3, "heldOut": 2}
    assert summary["currentVersion"] is None
    assert summary["budget"] == {
        "capCents": 500,
        "reservedCents": 0,
        "leftCents": 500,
        "proposalCents": 40,
    }
    assert summary["extent"] == {"min": [-1, -1, -1], "max": [1, 1, 1]}
    assert agent.rpc("ping")["result"] == {}
    rows = steps(db, sid)
    assert [(r.action, r.tool) for r in rows] == [("tool", "place_summary")]
    assert rows[0].key_id is not None and rows[0].at is not None


def test_frames_are_training_only_and_links_stay_in_the_place(
    client: TestClient, db: Session, judge: FakeJudge
) -> None:
    _, sid, sides, key = place(client, db)
    agent = Agent(client, key)
    first = agent.ok("list_frames", limit=2)
    assert [f["id"] for f in first["frames"]] == sides["train"][:2] and first["nextCursor"]
    rest = agent.ok("list_frames", cursor=first["nextCursor"], limit=2)
    assert [f["id"] for f in rest["frames"]] == sides["train"][2:] and rest["nextCursor"] is None
    frame = agent.ok("get_frame", id=sides["train"][0])
    assert frame["expiresInSeconds"] == 900 and frame["intrinsics"]["order"] == "fx fy cx cy"
    for kind in ("image", "depth"):
        assert (
            f"/scenes/{sid}/mcp/frames/" in frame[kind]["url"]
            and "X-Amz-Expires=900" in frame[kind]["url"]
        )
    # Held-out frames answer exactly as ids that do not exist, guessed or not.
    answers = [
        agent.refused("get_frame", id=ref)["message"].replace(ref, "?")
        for ref in [*sides["held"], "kf:held9", "kf:guess"]
    ]
    assert set(answers) == {"frame ? not found"}
    text = str(agent.tool("list_frames", limit=50)) + str(agent.tool("place_summary"))
    assert not any(ref in text for ref in sides["held"])


def test_photo_mesh_link(client: TestClient, db: Session, judge: FakeJudge) -> None:
    scene, sid, _, key = place(client, db)
    agent = Agent(client, key)
    assert agent.refused("get_photo_mesh")["code"] == "not_found"
    level = {
        "id": "real:x:lod0",
        "class": "mesh-lod",
        "layer": "real",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [-1] * 3 + [1] * 3,
        "provenance": "observed",
        "evidenceRefs": [],
        "lod": 0,
        "triangles": 12,
    }
    glb = base64.b64encode(b"glTF" + bytes(16)).decode()
    write = dict(op="upsert", element=level, previewBase64=glb, expectedVersion=0)
    assert client.post(scene + "/versions", json=write).is_success
    mesh = agent.ok("get_photo_mesh")
    assert mesh["levels"][0]["triangles"] == 12
    assert f"/scenes/{sid}/mcp/mesh/" in mesh["level"]["url"]
    assert agent.refused("get_photo_mesh", lod=3)["code"] == "not_found"


def test_propose_commits_through_the_ratchet(
    client: TestClient, db: Session, judge: FakeJudge
) -> None:
    scene, sid, sides, key = place(client, db)
    agent = Agent(client, key)
    assert agent.ok("get_current_model")["version"] is None
    proposal = agent.ok("propose_model", objects=[box("lamp")], note="a lamp")
    assert proposal["committed"] and proposal["version"] == 1 and proposal["costCents"] == 40
    assert proposal["comparison"]["psnr"]["verdict"] == "gain"
    assert proposal["worstRegions"][0]["bounds"] == [0, 0, 0, 1, 1, 1]
    assert [f.id for f in judge.requests[0].held] == sides["held"]
    current = agent.ok("get_current_model")
    (lamp,) = current["objects"]
    assert (
        lamp["id"] == "lamp"
        and lamp["elementId"] == "agent:model:lamp"
        and "meshBase64" not in lamp
    )
    assert lamp["offset"] is None and lamp["hidden"] is False and lamp["hasMesh"]
    assert agent.ok("get_current_model", includeMeshes=True)["objects"][0]["meshBase64"]
    # The same model again is an empty diff once judged: not committed, still charged.
    judge.gain = 2
    again = agent.ok("propose_model", objects=[box("lamp")])
    assert not again["committed"] and again["reason"] == "Empty diff"
    judge.gain = 0
    flat = agent.ok("propose_model", objects=[box("lamp", 5)])
    assert not flat["committed"] and "No improvement" in flat["reason"]
    feedback = agent.ok("get_feedback")
    assert feedback["run"] == flat["judgeRun"] and len(feedback["overlays"]) == 1
    assert all(f"/scenes/{sid}/mcp/feedback/" in url for url in feedback["overlays"])
    assert "/agent/judge/" not in str(feedback)
    # Never self-approved: the server names the author and the reviewer.
    info = client.get(scene + "/agent").json()
    assert (info["versions"][0]["author"], info["versions"][0]["reviewer"]) == ("customer", "judge")
    assert info["reservedCents"] == {str(sid): 120}
    sneaky = agent.refused("propose_model", objects=[box("chair")], approved=True, reviewer="opus")
    assert sneaky["code"] == "invalid_arguments"
    bad = dict(box("chair"), meshBase64=base64.b64encode(bytes(47)).decode())
    assert agent.refused("propose_model", objects=[bad])["code"] == "invalid_arguments"
    costs = [(r.tool, r.cost_cents) for r in steps(db, sid) if r.tool == "propose_model"]
    assert costs == [("propose_model", 40)] * 3 + [("propose_model", 0)] * 2
    notes = [r.note for r in steps(db, sid) if r.tool == "propose_model"]
    assert notes[0] == "committed v1" and (notes[-1] or "").startswith("invalid_arguments")


def test_scopes_and_wrong_place(client: TestClient, db: Session, judge: FakeJudge) -> None:
    _, sid, _, reader = place(client, db, "place:read")
    _, other, _, proposer = place(client, db, "model:propose")
    agent = Agent(client, reader)
    assert {t["name"] for t in agent.rpc("tools/list")["result"]["tools"]} == TOOLS - {
        "propose_model"
    }
    assert agent.refused("propose_model", objects=[box("lamp")])["code"] == "forbidden"
    # A key's place is the only place: no tool takes another, and extra arguments are refused.
    assert agent.ok("place_summary")["place"]["id"] == str(sid)
    assert agent.refused("place_summary", placeId=str(other))["code"] == "invalid_arguments"
    writer = Agent(client, proposer)
    assert {t["name"] for t in writer.rpc("tools/list")["result"]["tools"]} == {"propose_model"}
    assert writer.refused("place_summary")["code"] == "forbidden"
    assert writer.ok("propose_model", objects=[box("lamp")])["committed"]
    assert judge.requests[-1].scene_id == other
    assert Agent(client, reader).ok("get_current_model")["version"] is None


def test_agent_switch_and_budget_cap(client: TestClient, db: Session, judge: FakeJudge) -> None:
    scene, sid, _, key = place(client, db)
    agent = Agent(client, key)
    assert client.put(scene + "/agent/enabled", json={"enabled": False}).is_success
    for name, args in (
        ("list_frames", {}),
        ("log_step", {"note": "hi"}),
        ("propose_model", {"objects": [box("lamp")]}),
    ):
        assert agent.refused(name, **args)["code"] == "agent_disabled"
    assert agent.ok("place_summary")["agentEnabled"] is False
    assert client.put(scene + "/agent/enabled", json={"enabled": True}).is_success
    lease = client.post(
        scene + "/agent/claim", json=dict(region="r", fingerprint="f", scan=None)
    ).json()["lease"]["id"]
    assert agent.refused("propose_model", objects=[box("lamp")])["code"] == "agent_busy"
    assert client.post(
        scene + "/agent/steps", json=dict(lease=lease, action="reserve", reserveCents=480)
    ).is_success
    assert client.post(scene + "/agent/steps", json=dict(lease=lease, action="done")).is_success
    assert agent.ok("place_summary")["budget"]["leftCents"] == 20
    assert agent.refused("propose_model", objects=[box("lamp")])["code"] == "budget_exhausted"
    assert judge.requests == []
    assert agent.ok("log_step", note="giving up for today") == {"logged": True}
    status = client.get(scene + "/agent").json()
    assert (
        status["steps"][-1]["note"] == "giving up for today"
        and status["steps"][-1]["tool"] == "log_step"
    )
    assert status["reservedCents"] == {str(sid): 480}


def test_transport_and_auth_errors(
    client: TestClient, db: Session, judge: FakeJudge, monkeypatch: MonkeyPatch
) -> None:
    _, _, _, key = place(client, db)
    agent = Agent(client, key)
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    anonymous = client.post(MCP, json=ping)
    assert anonymous.status_code == 401 and anonymous.headers["www-authenticate"] == "Bearer"
    assert Agent(client, "wo_pk_" + "A" * 43).post(ping).status_code == 401
    owner = uuid4().hex
    monkeypatch.setattr(get_settings(), "api_write_token", owner)
    assert (
        Agent(client, owner).post(ping).status_code == 401
    )  # the owner's token is not a place key
    assert agent.post(ping).status_code == 200
    assert agent.post(ping, Origin="https://evil.example").status_code == 403
    # A preview of the web app may call the API, but not the agent tools.
    monkeypatch.setattr(get_settings(), "design_site_origin", "https://preview.example")
    assert agent.post(ping, Origin="https://preview.example").status_code == 403
    assert agent.post(ping, **{"MCP-Protocol-Version": "1999-01-01"}).status_code == 400
    assert agent.post([ping]).status_code == 400
    broken = client.post(
        MCP,
        content=b"{",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    assert broken.status_code == 400 and broken.json()["error"]["code"] == -32700
    assert agent.rpc("resources/list")["error"]["code"] == -32601
    assert agent.rpc("tools/call", {"name": "drop_tables"})["error"]["code"] == -32602
    assert client.get(MCP, headers={"Authorization": "Bearer " + key}).status_code == 405
    assert agent.post({"jsonrpc": "2.0", "id": 9, "result": {}}).status_code == 202


def test_a_failing_judge_still_records_its_charge(
    client: TestClient, db: Session, judge: FakeJudge
) -> None:
    _, sid, _, key = place(client, db)
    judge.evaluate = lambda request: judge_result_without_samples()  # type: ignore[method-assign]
    error = Agent(client, key).refused("propose_model", objects=[box("lamp")])
    assert error["code"] == "judge_failed"
    (row,) = [r for r in steps(db, sid) if r.tool == "propose_model"]
    assert row.cost_cents == 40 and row.note and row.note.startswith("judge_failed")


def judge_result_without_samples() -> Any:
    from app.services.model_judge import JudgeResult

    before = {"psnr": 1.0, "lpips": 0.1, "depthMm": 1.0}
    return JudgeResult(before=before, score=before, samples=[])


def test_a_deleted_place_answers_not_found(
    client: TestClient, db: Session, judge: FakeJudge
) -> None:
    scene, _, _, key = place(client, db)
    assert client.delete(scene).is_success
    agent = Agent(client, key)
    for name in ("place_summary", "list_frames", "log_step"):
        assert (
            agent.refused(name, **({"note": "x"} if name == "log_step" else {}))["code"]
            == "not_found"
        )


def test_a_long_judgement_keeps_the_connection_alive(
    client: TestClient, db: Session, judge: FakeJudge, monkeypatch: MonkeyPatch
) -> None:
    _, _, _, key = place(client, db)
    monkeypatch.setattr(mcp, "HEARTBEAT", 0.02)
    evaluate = judge.evaluate

    def slow(request: Any) -> Any:
        time.sleep(0.2)
        return evaluate(request)

    monkeypatch.setattr(judge, "evaluate", slow)
    agent = Agent(client, key)
    call = {"name": "propose_model", "arguments": {"objects": [box("lamp")]}}
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}
    with_token = {**message, "params": {**call, "_meta": {"progressToken": "p1"}}}
    lines = agent.post(with_token).text.splitlines()
    events = [json.loads(line[6:]) for line in lines if line.startswith("data: ")]
    assert events[0]["method"] == "notifications/progress"
    assert events[0]["params"]["progressToken"] == "p1"
    assert events[-1]["id"] == 1 and events[-1]["result"]["structuredContent"]["committed"]
    assert ": judging" in agent.post(message).text
    plain = agent.post(message, Accept="application/json")
    assert plain.headers["content-type"] == "application/json"


def test_without_a_judge_the_tools_say_so_and_nothing_is_charged(
    client: TestClient, db: Session, judge: FakeJudge
) -> None:
    _, sid, _, key = place(client, db)
    client.app.dependency_overrides.pop(get_judge)  # type: ignore[attr-defined]
    agent = Agent(client, key)
    summary = agent.ok("place_summary")
    assert summary["judgeConnected"] is False and summary["budget"]["proposalCents"] is None
    error = agent.refused("propose_model", objects=[box("lamp")])
    assert error["code"] == "judge_unavailable"
    assert all(row.cost_cents == 0 for row in steps(db, sid))


def test_a_busy_judge_charges_nothing(
    client: TestClient, db: Session, judge: FakeJudge, monkeypatch: MonkeyPatch
) -> None:
    _, _, _, key = place(client, db)
    monkeypatch.setattr(model_proposals, "JUDGING", BoundedSemaphore(1))
    model_proposals.JUDGING.acquire()
    error = Agent(client, key).refused("propose_model", objects=[box("lamp")])
    assert error["code"] == "judge_busy" and not judge.requests
    model_proposals.JUDGING.release()
    assert Agent(client, key).ok("propose_model", objects=[box("lamp")])["committed"]


def test_the_judge_gets_stored_keyframes_and_training_ones_only_once(
    client: TestClient, db: Session, judge: FakeJudge
) -> None:
    _, _, ids, key = place(client, db)
    agent = Agent(client, key)
    agent.ok("propose_model", objects=[box("lamp")])
    agent.ok("propose_model", objects=[box("lamp", 3)])
    first, second = judge.requests
    assert [f.id for f in first.held] == [f.id for f in second.held] == ids["held"]
    assert {f.id for f in first.train} == set(ids["train"]) and second.train == []
    assert all(f.pixels[:4] == b"T2KF" and len(f.pose) == 7 for f in first.train + first.held)
