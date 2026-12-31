"""The customer's own agent, our tools: a remote MCP server at /api/v1/mcp.

Streamable HTTP transport, stateless: every JSON-RPC request is one POST answered with
one JSON body (propose_model with a short event stream, see `_stream`) and no session id,
so any API machine can answer any call.
Written here rather than mounted from the `mcp` SDK because the SDK's ASGI app runs
outside FastAPI's dependencies (the place key, the database session, storage, the judge)
and needs a session-manager task in the app's lifespan; the four methods a tools-only
server needs are a page of code. Spec: modelcontextprotocol.io, 2025-06-18.

Authentication is the place key (`require_place_key`), and the key's place is the only
place: no tool takes a place id. Every tools/call writes a step to the place's agent
record (tool, short note, cost, time), refused calls included.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID, uuid4

import anyio
from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import DbSession, SettingsDep, Storage
from app.api.gate import require_place_key
from app.api.v1 import modeling
from app.api.v1.scenes import scene
from app.config import Settings
from app.models.base import utcnow
from app.models.scene import SceneScan
from app.schemas import agent_run as runs
from app.schemas import modeling as m
from app.services import (
    agent_money,
    agent_runs,
    consents,
    model_geometry,
    model_proposals,
    place_frames,
)
from app.services.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.services.model_judge import Judge, JudgeUnavailableError, get_judge
from app.services.place_keys import PlaceGrant
from app.services.scene_history import MODEL_PREFIX, agent_layer, visible_elements
from app.storage import ObjectStorage, StorageUnavailableError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/mcp", tags=["mcp"])

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2025-11-25")
SERVER_INFO = {"name": "hexapod-place-tools", "title": "Hexapod place tools", "version": "1.0.0"}
INSTRUCTIONS = (
    "Tools for one place, the one your key belongs to. Read the training frames and the "
    "current model, propose a better model with propose_model, and read get_feedback. "
    "Held-out frames are never shown: they are how proposals are judged. A proposal is "
    "committed only when the judge measures a gain beyond noise and no metric worse."
)
#: A proposal's meshes are capped at 4 MiB of base64 (ModelDraft); leave room for JSON.
MAX_BODY = 6 * 1024 * 1024
HEARTBEAT = 10.0


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(Args):
    pass


class ListFrames(Args):
    cursor: int | None = Field(default=None, ge=0, description="nextCursor of the last page")
    limit: int = Field(default=20, ge=1, le=50)


class GetFrame(Args):
    id: str = Field(min_length=1, max_length=160)


class GetPhotoMesh(Args):
    lod: int | None = Field(default=None, ge=0, le=16, description="0 is the coarsest")


class GetCurrentModel(Args):
    include_meshes: bool = Field(default=False, alias="includeMeshes")


class ProposeModel(Args):
    objects: list[m.ObjectModel] = Field(min_length=1, max_length=64)
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def size_limit(self) -> ProposeModel:
        if sum(len(o.mesh_base64 or "") for o in self.objects) > 4_194_304:
            raise ValueError("Oversized model")
        return self


class LogStep(Args):
    note: str = Field(min_length=1, max_length=160)


@dataclass
class Call:
    db: Session
    storage: ObjectStorage
    judge: Judge
    grant: PlaceGrant
    settings: Settings
    #: Set by a tool that spends money, for its step row.
    cost_cents: int = 0
    note: str | None = None

    @property
    def place(self) -> UUID:
        return self.grant.scene_id


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    args: type[Args]
    run: Callable[[Call, Any], dict[str, Any]]
    scope: str = "place:read"
    read_only: bool = True
    #: Still answers with the agent switched off, so an agent can see that it is off.
    when_disabled: bool = False

    def listing(self) -> dict[str, Any]:
        schema = self.args.model_json_schema(by_alias=True)
        schema.pop("title", None)
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": False,
                "openWorldHint": False,
            },
        }


def _version(state: m.AgentStatus) -> m.ModelVersion | None:
    return state.versions[-1] if state.versions else None


def place_summary(call: Call, _: NoArgs) -> dict[str, Any]:
    head = scene(call.db, call.place)
    state = modeling.status(call.db, head)
    scans = call.db.scalars(
        select(SceneScan)
        .where(SceneScan.scene_id == head.id, SceneScan.deleted_at.is_(None))
        .order_by(SceneScan.started_at)
    )
    now = utcnow()
    boxes = [
        e.bounds
        for e in visible_elements(call.db, head.id, now, now)
        if not agent_layer(e.layer) and len(e.bounds) == 6
    ]
    window = place_frames.frames(call.db, head.id)
    latest = _version(state)
    key = model_proposals.budget_key(call.db, head.id)
    reserved = state.reserved_cents.get(key, 0)
    return {
        "place": {"id": str(head.id), "name": head.name},
        "agentEnabled": head.agent_enabled,
        "scans": [
            {
                "id": str(s.id),
                "startedAt": s.started_at.isoformat(),
                "stoppedAt": s.stopped_at.isoformat() if s.stopped_at else None,
                "quality": s.quality,
                "placement": s.placement,
            }
            for s in scans
        ],
        "extent": (
            {
                "min": [min(b[i] for b in boxes) for i in range(3)],
                "max": [max(b[i + 3] for b in boxes) for i in range(3)],
            }
            if boxes
            else None
        ),
        "frames": {
            "training": sum(not f.held for f in window),
            "heldOut": sum(f.held for f in window),
        },
        "currentVersion": latest.model_dump(
            mode="json", by_alias=True, include={"version", "at", "score", "before", "provenance"}
        )
        if latest
        else None,
        # False: propose_model answers judge_unavailable, and nothing can be committed yet.
        "judgeConnected": call.judge.available,
        "budget": {
            "capCents": model_proposals.RESERVE_CAP,
            "reservedCents": reserved,
            "leftCents": model_proposals.RESERVE_CAP - reserved,
            "proposalCents": call.judge.cents if call.judge.available else None,
        },
    }


def list_frames(call: Call, args: ListFrames) -> dict[str, Any]:
    frames = [
        f for f in place_frames.training(call.db, call.place) if f.version > (args.cursor or 0)
    ]
    page = frames[: args.limit]
    return {
        "frames": [
            {"id": f.id, "pose": f.pose, "createdAt": f.created_at.isoformat()} for f in page
        ],
        "nextCursor": page[-1].version if len(frames) > args.limit else None,
    }


def get_frame(call: Call, args: GetFrame) -> dict[str, Any]:
    frame = place_frames.training_frame(call.db, call.place, args.id)
    return place_frames.frame_links(call.db, call.storage, call.place, frame)


def get_photo_mesh(call: Call, args: GetPhotoMesh) -> dict[str, Any]:
    return place_frames.photo_mesh(call.db, call.storage, call.place, args.lod)


def get_current_model(call: Call, args: GetCurrentModel) -> dict[str, Any]:
    head = scene(call.db, call.place)
    latest = _version(modeling.status(call.db, head))
    if latest is None:
        return {"version": None, "objects": [], "baseline": "the classical photo mesh"}
    stored = modeling.model(head.id, latest.version, call.db)
    exclude = None if args.include_meshes else {"mesh_base64"}
    summaries = {obj.key: model_geometry.summary(obj) for obj in stored.objects}
    return {
        "version": latest.version,
        "provenance": latest.provenance,
        "score": latest.score.model_dump(by_alias=True),
        "objects": [
            {
                "id": obj.key,
                "elementId": MODEL_PREFIX + obj.key,
                "hasMesh": obj.mesh_base64 is not None,
                **obj.model_dump(mode="json", by_alias=True, exclude=exclude),
                "box": summaries[obj.key][0].model_dump(mode="json", by_alias=True),
                "footprint": summaries[obj.key][1],
                "meshPath": f"/api/v1/scenes/{head.id}/agent/versions/{latest.version}"
                f"/elements/{obj.key}/mesh",
            }
            for obj in stored.objects
        ],
    }


def propose_model(call: Call, args: ProposeModel) -> dict[str, Any]:
    def charged(cents: int) -> None:
        call.cost_cents = cents  # Recorded on the step even if the judge then fails.

    run = agent_runs.for_key(call.db, call.grant, optional=True)
    charge_id = uuid4()
    outcome = runs.ChargeSettle(units=runs.JudgeUnits())
    if run:
        agent_runs.check_enabled(call.db, call.settings, run)

        def reserve_judge() -> None:
            agent_money.reserve(
                call.db,
                call.settings,
                run,
                runs.ChargeReserve(
                    id=charge_id, kind="judge", provider="modal", units=runs.JudgeUnits()
                ),
            )

        call.db.info["reserve_judge"] = reserve_judge
        call.db.info["proposal_grant"] = call.grant
    try:
        result = model_proposals.propose(
            call.db, call.storage, call.judge, call.place, args.objects, args.note, charged
        )
    except Exception as exc:
        if run and call.cost_cents:
            call.db.rollback()
            if isinstance(exc, JudgeUnavailableError):
                outcome = runs.ChargeSettle(unknown=True)
        raise
    finally:
        call.db.info.pop("reserve_judge", None)
        call.db.info.pop("proposal_grant", None)
        if run and call.cost_cents:
            # The judge costs one evaluation even if its answer is unusable.
            current = agent_runs.locked(call.db, call.place, run.id)
            agent_money.settle(call.db, call.settings, current, charge_id, outcome)
            call.db.commit()
    call.note = (
        f"committed v{result.version}" if result.committed else f"not committed: {result.reason}"
    )
    return result.model_dump(mode="json", by_alias=True)


def get_feedback(call: Call, _: NoArgs) -> dict[str, Any]:
    return model_proposals.feedback(call.db, call.storage, call.place)


def log_step(call: Call, args: LogStep) -> dict[str, Any]:
    call.note = args.note
    return {"logged": True}


TOOLS = {
    tool.name: tool
    for tool in (
        Tool(
            "place_summary",
            "Place summary",
            "Scans, extent, training and held-out frame counts, the current model version and "
            "its metrics, the scan's budget left (cents) and whether the agent is enabled.",
            NoArgs,
            place_summary,
            when_disabled=True,
        ),
        Tool(
            "list_frames",
            "List training frames",
            "Training frames only, oldest first, in pages: id, camera pose "
            "[x, y, z, qx, qy, qz, qw] and time. Held-out frames are never listed.",
            ListFrames,
            list_frames,
        ),
        Tool(
            "get_frame",
            "Get a training frame",
            "15-minute links to one training frame's JPEG and depth grid, its intrinsics and pose.",
            GetFrame,
            get_frame,
        ),
        Tool(
            "get_photo_mesh",
            "Get the photo mesh",
            "The scan's textured photo mesh levels, and a 15-minute GLB link to one.",
            GetPhotoMesh,
            get_photo_mesh,
        ),
        Tool(
            "get_current_model",
            "Get the current model",
            "The latest committed model version: objects with ids, parts, bounds, hints "
            "(class, movable, material, hinge), a gravity-aligned box and floor footprint, "
            "the owner's offsets and hidden flags, and meshPath for the full mesh with this "
            "key (keep each object's id when you change it).",
            GetCurrentModel,
            get_current_model,
        ),
        Tool(
            "propose_model",
            "Propose a model",
            "Submit a whole candidate model (objects in triangles-v1 or photo-v1, with the "
            "class/movable/material/hinge hints filled where known). The judge "
            "measures it on held-out cameras; it is committed only if it beats the current "
            "version beyond noise with no metric worse. Costs the judge's cents from the "
            "scan's 500-cent budget. Returns the metrics, the verdict and the worst regions.",
            ProposeModel,
            propose_model,
            scope="model:propose",
            read_only=False,
        ),
        Tool(
            "get_feedback",
            "Get judge feedback",
            "The last judgement's worst regions and coarse error-map image links.",
            NoArgs,
            get_feedback,
        ),
        Tool(
            "log_step",
            "Log a step",
            "Write a short note to the place's agent log, shown to the owner.",
            LogStep,
            log_step,
            read_only=False,
        ),
    )
}


class ToolRefusedError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def call_tool(call: Call, name: str, arguments: Any) -> dict[str, Any]:
    tool = TOOLS[name]
    if tool.scope not in call.grant.scopes:
        raise ToolRefusedError("forbidden", f"This place key lacks {tool.scope}")
    try:
        # Every tool, place_summary too, answers not_found for a deleted place.
        head = scene(call.db, call.place)
        if (not head.agent_enabled and not tool.when_disabled) or not consents.permitted(
            call.db, call.settings, call.place
        ):
            raise ToolRefusedError(
                "agent_disabled", "The owner switched the agent off for this place"
            )
        try:
            args = tool.args.model_validate(arguments or {})
        except ValidationError as exc:
            detail = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}"
                for e in exc.errors()[:5]
            )
            raise ToolRefusedError("invalid_arguments", detail) from None
        return tool.run(call, args)
    except ConflictError as exc:
        raise ToolRefusedError(exc.code or "conflict", str(exc)) from exc
    except NotFoundError as exc:
        raise ToolRefusedError("not_found", str(exc)) from exc
    except JudgeUnavailableError as exc:
        raise ToolRefusedError("judge_failed", str(exc)) from exc
    except (InvalidInputError, ForbiddenError) as exc:
        raise ToolRefusedError("refused", str(exc)) from exc
    except StorageUnavailableError as exc:
        raise ToolRefusedError(
            "storage_unavailable", "Frame and mesh links are unavailable"
        ) from exc


def tools_call(call: Call, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    try:
        result = call_tool(call, str(name), params.get("arguments"))
        failure = None
    except ToolRefusedError as exc:
        call.db.rollback()
        failure = f"{exc.code}: {exc}"
        result = {"error": {"code": exc.code, "message": str(exc)}}
    modeling.record_step(
        call.db,
        call.place,
        "tool",
        tool=str(name),
        note=failure or call.note,
        cost_cents=call.cost_cents,
        key_id=call.grant.key_id,
    )
    call.db.commit()
    text = json.dumps(result, separators=(",", ":"), allow_nan=False)
    answer: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": bool(failure)}
    if not failure:
        answer["structuredContent"] = result
    return answer


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle(call: Call, message: Any) -> dict[str, Any] | None:
    """One JSON-RPC message; None for a notification or a response."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid request")
    if "method" not in message:
        return None  # A response to a request we never send; accepted and ignored.
    rid, method = message.get("id"), message["method"]
    if rid is None:
        return None  # notifications/initialized, notifications/cancelled, ...
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(rid, -32602, "Invalid params")
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        result: dict[str, Any] = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [t.listing() for t in TOOLS.values() if t.scope in call.grant.scopes]}
    elif method == "tools/call":
        if params.get("name") not in TOOLS:
            return _error(rid, -32602, f"Unknown tool: {params.get('name')}")
        result = tools_call(call, params)
    else:
        return _error(rid, -32601, f"Method not found: {method}")
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _slow(message: Any) -> bool:
    params = message.get("params") if isinstance(message, dict) else None
    return (
        isinstance(params, dict)
        and message.get("method") == "tools/call"
        and params.get("name") == "propose_model"
        and message.get("id") is not None
    )


async def _stream(call: Call, message: dict[str, Any]) -> AsyncIterator[str]:
    """Judging takes minutes, and proxies and clients drop a silent request after one. So
    the answer comes as the transport's event stream, with a sign of life every
    `HEARTBEAT` seconds: a progress notification if the client asked for them, which also
    resets its own timeout, else a comment. A client that leaves loses only the answer:
    the proposal is finished and get_feedback has it."""
    work = asyncio.create_task(run_in_threadpool(handle, call, message))
    meta = message["params"].get("_meta")
    token = meta.get("progressToken") if isinstance(meta, dict) else None
    beat = 0
    try:
        while not (await asyncio.wait({work}, timeout=HEARTBEAT))[0]:
            beat += 1
            if token is None:
                yield ": judging\n\n"
                continue
            note = {"progressToken": token, "progress": beat, "message": "Judging"}
            yield _event({"jsonrpc": "2.0", "method": "notifications/progress", "params": note})
        yield _event(work.result())
    finally:
        # The database session closes after this: never while the thread still uses it.
        with anyio.CancelScope(shield=True):
            await asyncio.wait({work})


def _event(message: Any) -> str:
    return f"event: message\ndata: {json.dumps(message, separators=(',', ':'))}\n\n"


Grant = Annotated[PlaceGrant, Depends(require_place_key())]
JudgeDep = Annotated[Judge, Depends(get_judge)]


@router.post("", include_in_schema=False)
async def endpoint(
    request: Request,
    settings: SettingsDep,
    db: DbSession,
    storage: Storage,
    judge: JudgeDep,
    grant: Grant,
) -> Response:
    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.api_cors_origins:
        return JSONResponse(_error(None, -32600, "Origin not allowed"), status_code=403)
    version = request.headers.get("mcp-protocol-version")
    if version is not None and version not in PROTOCOL_VERSIONS:
        return JSONResponse(_error(None, -32600, "Unsupported protocol version"), status_code=400)
    length = request.headers.get("content-length")
    if length is not None and (not length.isdigit() or int(length) > MAX_BODY):
        return JSONResponse(_error(None, -32600, "Request too large"), status_code=413)
    body = await request.body()
    if len(body) > MAX_BODY:
        return JSONResponse(_error(None, -32600, "Request too large"), status_code=413)
    try:
        message = json.loads(body)
    except ValueError:
        return JSONResponse(_error(None, -32700, "Parse error"), status_code=400)
    if isinstance(message, list):
        # Batches left the protocol in 2025-06-18.
        return JSONResponse(_error(None, -32600, "Batches are not supported"), status_code=400)
    call = Call(db=db, storage=storage, judge=judge, grant=grant, settings=settings)
    if _slow(message) and "text/event-stream" in request.headers.get("accept", ""):
        return StreamingResponse(
            _stream(call, message),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    answer = await run_in_threadpool(handle, call, message)
    if answer is None:
        return Response(status_code=202)
    return JSONResponse(answer)


@router.get("", include_in_schema=False)
@router.delete("", include_in_schema=False)
def no_stream() -> Response:
    """No server-initiated stream and no sessions to end (stateless transport)."""
    return Response(status_code=405, headers={"Allow": "POST"})
