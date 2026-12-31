"""Serialize one modeling job per place. The room is only a fan-out channel."""

from datetime import timedelta
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    DbSession,
    SettingsDep,
    Storage,
    require_scene_operator,
    write_token_scheme,
)
from app.api.gate import caller_of, require_place_key
from app.api.v1.scenes import append, operator, scene
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.agent_consent import AgentConsent
from app.models.agent_step import AgentStep
from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.models.scene_library import LibraryEntry
from app.schemas import modeling as m
from app.schemas.agent_run import AgentSwitch
from app.schemas.scene import ElementCreate, RevisionCreate, RevisionRead
from app.services import agent_runs, consents, model_edits, model_geometry, model_proposals
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.model_ratchet import assess
from app.services.scene_history import MODEL_PREFIX, visible_elements

router = APIRouter(prefix="/scenes/{scene_id}/agent", tags=["scenes"], dependencies=operator)
#: Reads the owner and a place key (place:read, its own place) share; each route checks.
shared = APIRouter(prefix="/scenes/{scene_id}/agent", tags=["scenes"])
#: One page of steps. The Simulator polls every 2 s, so this is one indexed query.
STEP_PAGE = 50
#: Kept on the record by the API itself, never stored in it.
DERIVED = {"agent_enabled", "steps", "steps_before"}


def steps(
    db: Session, sid: UUID, before: int | None = None
) -> tuple[list[m.StepRecord], int | None]:
    stmt = select(AgentStep).where(AgentStep.scene_id == sid)
    if before is not None:
        stmt = stmt.where(AgentStep.seq < before)
    rows = list(db.scalars(stmt.order_by(AgentStep.seq.desc()).limit(STEP_PAGE + 1)))
    more = len(rows) > STEP_PAGE
    rows = rows[:STEP_PAGE][::-1]
    return [
        m.StepRecord(
            seq=row.seq,
            at=row.at,
            action=row.action,
            tool=row.tool,
            note=row.note,
            cost_cents=row.cost_cents,
            **row.data,
        )
        for row in rows
    ], rows[0].seq if more else None


def record_step(
    db: Session,
    sid: UUID,
    action: str,
    *,
    tool: str | None = None,
    note: str | None = None,
    cost_cents: int = 0,
    key_id: UUID | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    """Append a step. The caller commits, with whatever the step did."""
    db.add(
        AgentStep(
            scene_id=sid,
            at=utcnow(),
            action=action,
            tool=tool,
            note=note[:160] if note else None,
            cost_cents=cost_cents,
            key_id=key_id,
            data=data or {},
        )
    )


def active(db: Session, head: Scene) -> bool:
    settings = db.info.get("rights_settings")
    if not head.agent_enabled or settings is None or not settings.rights:
        return head.agent_enabled
    return consents.permitted(db, settings, head.id) and (
        head.owner_id != FOUNDER_ACCOUNT_ID or consents.home_review(db, settings, head.id)
    )


def status(db: Session, head: Scene, before: int | None = None) -> m.AgentStatus:
    record = db.get(LibraryEntry, (head.id, "agent", "queue", 1))
    data = {k: v for k, v in (record.data if record else {}).items() if k not in ("steps",)}
    state = m.AgentStatus.model_validate(data)
    state.agent_enabled = active(db, head)
    state.steps, state.steps_before = steps(db, head.id, before)
    return state


def enabled_scene(db: DbSession, scene_id: UUID) -> Scene:
    head = scene(db, scene_id, lock=True)
    if not active(db, head):
        raise ConflictError("Scan changed or paused", code="agent_disabled")
    return head


def save(db: Session, sid: UUID, state: m.AgentStatus) -> m.AgentStatus:
    db.merge(
        LibraryEntry(
            scene_id=sid,
            kind="agent",
            key="queue",
            version=1,
            data=state.model_dump(mode="json", exclude=DERIVED),
        )
    )
    if reserve := db.info.pop("reserve_judge", None):
        # Finish the scan write before taking the global budget lock. Both commit together.
        db.flush()
        reserve()
    db.commit()
    state.steps, state.steps_before = steps(db, sid)
    return state


def check_scan(db: DbSession, head: Scene, scan_id: UUID | None) -> None:
    scan = db.scalar(
        select(SceneScan)
        .where(SceneScan.scene_id == head.id, SceneScan.deleted_at.is_(None))
        .order_by(SceneScan.started_at.desc(), SceneScan.id.desc())
        .limit(1)
        .with_for_update()
    )
    if (scan.id if scan else None) != scan_id or (
        scan and scan.stopped_at and not head.keep_improving
    ):
        raise ConflictError("Scan changed or paused")


def owner(
    db: DbSession, head: Scene, state: m.AgentStatus, lease: UUID, *, releasing: bool = False
) -> m.Lease:
    current = state.lease
    if not current or current.id != lease or current.expires <= utcnow():
        raise ConflictError("Expired agent lease", code="agent_lease_lost")
    if not releasing:
        check_scan(db, head, current.scan)
    return current


@router.get("")
def read(
    scene_id: UUID,
    db: DbSession,
    steps_before: Annotated[int | None, Query(alias="stepsBefore", ge=1)] = None,
) -> m.AgentStatus:
    """Cheap enough to poll: the record, the switch and one page of steps, three reads."""
    return status(db, scene(db, scene_id), steps_before)


def consent(db: Session, scene_id: UUID, enabled: bool) -> m.AgentEnabled:
    row = db.scalar(
        select(AgentConsent)
        .where(AgentConsent.scene_id == scene_id)
        .order_by(AgentConsent.seq.desc())
        .limit(1)
    )
    return m.AgentEnabled(
        enabled=enabled,
        consent_at=row.at if row else None,
        consent_source=row.source if row else None,
    )


@router.get("/enabled")
def get_enabled(scene_id: UUID, db: DbSession) -> m.AgentEnabled:
    return consent(db, scene_id, active(db, scene(db, scene_id)))


@router.put("/enabled")
def set_enabled(
    scene_id: UUID, value: AgentSwitch, db: DbSession, request: Request
) -> m.AgentEnabled:
    """The person's yes or withdrawal. Every call is recorded in agent_consents.

    Only the place's owner reaches this (the modeling worker's token and place keys are
    refused): the signed-in customer, or us with the write token on our own places.
    "open" marks a development API with no token.
    """
    head = scene(db, scene_id, lock=True)
    if value.route and value.text_version != agent_runs.CONSENT_TEXT[value.route]:
        raise ConflictError("Consent wording changed", code="consent_required")
    settings = request.app.state.settings
    if settings.rights and value.enabled:
        consents.bind(db, settings, caller_of(request).person_id, scene_id)
    head.agent_enabled = value.enabled
    caller = caller_of(request)
    kinds = {"customer": "customer", "anonymous": "open"}
    db.add(
        AgentConsent(
            scene_id=scene_id,
            at=utcnow(),
            enabled=value.enabled,
            actor_kind=kinds.get(caller.kind, "owner_token"),
            actor_id=caller.owner_id,
            source=value.source,
            route=value.route,
            text_version=value.text_version,
        )
    )
    if not value.enabled:
        agent_runs.cancel_place(db, scene_id)
        # Fence even a rapid off/on cycle. Keep pending tasks, scores and reservations.
        state = status(db, head)
        if state.lease:
            state.lease = None
            save(db, scene_id, state)
            return consent(db, scene_id, value.enabled)
    db.commit()
    return consent(db, scene_id, value.enabled)


@router.post("/tasks")
def nudge(scene_id: UUID, value: m.Nudge, db: DbSession) -> m.AgentStatus:
    head = scene(db, scene_id, lock=True)
    state = status(db, head)
    if len(state.tasks) >= 100:
        raise ConflictError("Task queue full")
    assert value.text is not None
    state.tasks.append(m.Task(id=uuid4(), text=value.text, source=value.source, due=utcnow()))
    return save(db, scene_id, state)


@router.post("/claim")
def claim(scene_id: UUID, value: m.Claim, db: DbSession, request: Request) -> m.AgentStatus:
    head = enabled_scene(db, scene_id)
    if caller_of(request).kind == "agent" and head.owner_id != FOUNDER_ACCOUNT_ID:
        # The home runner works on the founder's personal Claude and ChatGPT plans, which
        # are never used for a customer's place, consent or support grant or not. It also
        # checks its own list (AGENT_PERSONAL_SCENES), but older ones don't have it.
        raise ConflictError("The home modeling worker does not work on customers' places")
    check_scan(db, head, value.scan)
    state = status(db, head)
    now = utcnow()
    if (state.lease and state.lease.expires > now) or (state.retry_at and state.retry_at > now):
        raise ConflictError("Agent busy or blocked")
    if value.task:
        if not any(
            t.id == value.task and t.due <= now and (not t.region or t.region == value.region)
            for t in state.tasks
        ):
            raise ConflictError("Task no longer pending")
    elif state.completed.get(value.region) == value.fingerprint:
        raise ConflictError("Already evaluated")
    state.lease = m.Lease(**value.model_dump(), id=uuid4(), expires=now + timedelta(minutes=10))
    state.retry_at = None
    return save(db, scene_id, state)


@router.post("/steps")
def step(scene_id: UUID, value: m.Step, db: DbSession) -> m.AgentStatus:
    head = enabled_scene(db, scene_id)
    state = status(db, head)
    lease = owner(db, head, state, value.lease, releasing=value.action == "blocked")
    if value.action == "reserve":
        key = str(lease.scan or scene_id)
        total = state.reserved_cents.get(key, 0) + value.reserve_cents
        if not value.reserve_cents or total > 500:
            raise ConflictError("Scan budget exhausted")
        state.reserved_cents[key] = total
    elif value.action == "blocked":
        state.retry_at = utcnow() + timedelta(minutes=5)
        state.lease = None
    elif value.action in ("done", "rejected"):
        state.completed[lease.region] = lease.fingerprint
        state.tasks = [t for t in state.tasks if t.id != lease.task]
        state.lease = None
        if value.schedule_seconds:
            state.tasks.append(
                m.Task(
                    id=uuid4(),
                    text="Revisit " + lease.region,
                    region=lease.region,
                    due=utcnow() + timedelta(seconds=value.schedule_seconds),
                )
            )
    record_step(
        db,
        scene_id,
        value.action,
        note=value.reason,
        data=value.model_dump(mode="json", exclude={"action"}, exclude_defaults=True),
    )
    return save(db, scene_id, state)


@router.get("/versions/{version}")
def visible_model(scene_id: UUID, version: int, db: DbSession) -> m.VisibleModel:
    from app.services.scene_history import hidden_publishers, hidden_reference

    stored = model(scene_id, version, db)
    hidden = hidden_publishers(db, scene_id)
    stored.evidence = [ref for ref in stored.evidence if not hidden_reference(ref, hidden)]
    stored.held = [ref for ref in stored.held if not hidden_reference(ref, hidden)]
    stored.samples = [row for row in stored.samples if not hidden_reference(row.ref, hidden)]
    return m.VisibleModel.model_validate(stored.model_dump(by_alias=True))


def model(scene_id: UUID, version: int, db: DbSession) -> m.StoredModel:
    scene(db, scene_id)
    record = db.get(LibraryEntry, (scene_id, "agent", "model", version))
    if not record:
        raise NotFoundError("Agent model", version)
    return m.StoredModel.model_validate(record.data)


@router.get("/versions/{version}/compare")
def compare(scene_id: UUID, version: int, db: DbSession, storage: Storage) -> m.VersionCompare:
    """Held-out photo and render pairs from the judge's stored renders, and the version's
    measurements: the Simulator's compare view. No new GPU work. The owner's view only:
    the modeling worker's token and place keys cannot reach it."""
    head = scene(db, scene_id)
    info = next((v for v in status(db, head).versions if v.version == version), None)
    stored = model(scene_id, version, db)
    if info is None:
        raise NotFoundError("Agent model", version)
    samples = {row.ref: row for row in stored.samples}
    pairs = (
        model_proposals.renders(db, storage, scene_id, stored.judge_run)
        if storage.available
        else []
    )
    return m.VersionCompare(
        version=version,
        provenance=info.provenance,
        before=info.before,
        score=info.score,
        comparison=info.comparison,
        pairs=[
            m.ComparePair(
                **pair,
                before=samples[pair["ref"]].before if pair["ref"] in samples else None,
                score=samples[pair["ref"]].score if pair["ref"] in samples else None,
            )
            for pair in pairs
        ],
    )


def publish(
    db: DbSession,
    head: Scene,
    state: m.AgentStatus,
    draft: m.StoredModel,
    region: str,
    restored: int | None = None,
    provenance: Literal["inferred", "edited"] = "inferred",
) -> m.Publication:
    parent = state.versions[-1].version if state.versions else 0
    if parent != draft.parent:
        raise ConflictError("Model head changed")
    now = utcnow()
    active = {e.id: e for e in visible_elements(db, head.id, now, now)}
    refs = set(draft.evidence + draft.held)
    if len(refs) != len(draft.evidence) + len(draft.held) or any(
        k not in active or active[k].layer != "photo" or active[k].class_name != "keyframe"
        for k in refs
    ):
        raise ConflictError("Missing or overlapping evidence")
    previous = {o.key: o for o in model(head.id, parent, db).objects} if parent else {}
    proposed = {o.key: o for o in draft.objects}
    if len(proposed) != len(draft.objects):
        raise InvalidInputError("Duplicate object")
    changed = [k for k, obj in proposed.items() if previous.get(k) != obj]
    removed = sorted(previous.keys() - proposed.keys())
    if not changed and not removed:
        raise ConflictError("Empty diff")
    if grant := db.info.get("proposal_grant"):
        agent_runs.keep_version(db, grant, parent + 1)
    result = []
    for key in changed + removed:
        eid = MODEL_PREFIX + key
        expected = active[eid].version if eid in active else 0
        if key in removed:
            write = RevisionCreate(op="remove", id=eid, expected_version=expected)
        else:
            obj = proposed[key]
            cited = [f"agent/{obj.mesh_format}"] if obj.mesh_base64 else []
            cited += draft.evidence
            if obj.edited:
                cited.append(f"edit:{obj.edited}")
            box, footprint = model_geometry.summary(obj)
            write = RevisionCreate(
                op="upsert",
                expected_version=expected,
                preview_base64=obj.mesh_base64,
                element=ElementCreate(
                    id=eid,
                    class_name=obj.class_name or obj.name,
                    layer="agent/" + obj.stage,
                    pose=obj.parts[0].pose,
                    bounds=obj.bounds,
                    parts=obj.parts,
                    provenance="edited" if obj.edited else "inferred",
                    evidence_refs=cited,
                    offset=obj.offset,
                    hidden=obj.hidden,
                    movable=obj.movable,
                    material=obj.material,
                    hinge=obj.hinge,
                    box=box,
                    footprint=footprint,
                ),
            )
        result.append(
            RevisionRead.model_validate(append(db, head, write, now, model_publication=True))
        )
    info = m.ModelVersion(
        version=parent + 1,
        region=region,
        at=now,
        author=draft.author,
        reviewer=draft.reviewer,
        before=draft.before,
        score=draft.score,
        changed=changed,
        removed=removed,
        restored=restored,
        comparison=draft.comparison,
        provenance=provenance,
    )
    db.add(
        LibraryEntry(
            scene_id=head.id,
            kind="agent",
            key="model",
            version=info.version,
            data=draft.model_dump(mode="json"),
        )
    )
    # Warnings, not refusals: the agent's next step reads them, the version stands.
    warnings = model_geometry.overlaps(draft.objects)
    for warning in warnings:
        record_step(db, head.id, "warning", note=f"v{info.version}: {warning}")
    state.versions = [*state.versions[-49:], info]
    save(db, head.id, state)
    return m.Publication(version=info, revisions=result, warnings=warnings)


@router.post("/versions")
def commit(scene_id: UUID, value: m.ModelDraft, db: DbSession) -> m.Publication:
    head = enabled_scene(db, scene_id)
    state = status(db, head)
    lease = owner(db, head, state, value.lease)
    if not value.approved or value.author == value.reviewer:
        raise ConflictError("Independent review required")
    try:
        result = assess([row.model_dump(by_alias=True) for row in value.samples], value.held)
    except (ValueError, OverflowError) as exc:
        raise ConflictError("Invalid held camera measurements") from exc
    if result.before != value.before.model_dump(
        by_alias=True
    ) or result.score != value.score.model_dump(by_alias=True):
        raise ConflictError("Scores do not match held camera measurements")
    if not result.improved:
        raise ConflictError("No improvement beyond measured noise or a metric regressed")
    old = model(scene_id, state.versions[-1].version, db) if state.versions else None
    if old and (set(old.held) & set(value.evidence) or set(old.evidence) & set(value.held)):
        raise ConflictError("Evidence changed partition")
    stored = m.StoredModel(
        **value.model_dump(), comparison=m.Comparison.model_validate(result.comparison)
    )
    stored.objects = model_edits.carry(old.objects if old else [], stored.objects)
    return publish(db, head, state, stored, lease.region)


@router.post("/rollback/{version}")
def rollback(scene_id: UUID, version: int, db: DbSession) -> m.Publication:
    """Explicit operator restore of an already reviewed snapshot. Invalidate pending work."""
    head = scene(db, scene_id, lock=True)
    state = status(db, head)
    draft = model(scene_id, version, db)
    draft.parent = state.versions[-1].version
    state.lease = None
    state.completed.clear()
    return publish(db, head, state, draft, "rollback", version)


@router.post("/versions/{version}/restore")
def restore(scene_id: UUID, version: int, db: DbSession) -> m.Publication:
    """The Simulator's Restore: a new version copying `version`, edits included."""
    return rollback(scene_id, version, db)


@router.post("/versions/{version}/edits")
def edit(scene_id: UUID, version: int, value: m.ModelEdits, db: DbSession) -> m.Publication:
    """The owner moves or hides objects of the latest version. Not judged: the version
    says `provenance: edited` and keeps its parent's scores. Parts and mesh bytes stay as
    built; offsets compose. Only the owner's write token reaches this (the modeling
    worker's token and place keys do not)."""
    head = scene(db, scene_id, lock=True)
    state = status(db, head)
    latest = state.versions[-1].version if state.versions else 0
    if not latest or version != latest:
        raise ConflictError(f"Version {version} is not the latest", code="stale_version")
    draft = model(scene_id, version, db)
    draft.objects = model_edits.apply(value, draft.objects, latest + 1)
    draft.parent = latest
    draft.author, draft.reviewer, draft.approved = "owner", None, False
    draft.samples, draft.comparison, draft.judge_run, draft.lease = [], None, None, None
    return publish(db, head, state, draft, "edit", provenance="edited")


def object_reader(
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(write_token_scheme)],
) -> None:
    """The owner's write token, or a place key with place:read for this place (while the
    agent is on there, as for the MCP tools)."""
    if caller_of(request).kind == "place-key":
        grant = require_place_key("place:read")(request)
        head = scene(db, grant.scene_id)
        if not active(db, head):
            raise ConflictError("The modeling agent is off for this place", code="agent_disabled")
        return
    require_scene_operator(request, settings, credentials)


@shared.get(
    "/versions/{version}/elements/{key}/mesh",
    dependencies=[Depends(object_reader)],
    response_class=Response,
    responses={
        200: {
            "content": {"application/octet-stream": {}, "model/gltf-binary": {}},
            "description": "triangles-v1, or a binary GLB when that would pass 1 MB.",
        }
    },
)
def object_mesh(
    scene_id: UUID,
    version: int,
    key: str,
    db: DbSession,
    kind: Annotated[Literal["auto", "triangles-v1", "glb"], Query(alias="format")] = "auto",
) -> Response:
    """One object's full triangle mesh, in place metres with +Y up (gravity-aligned): its
    stored geometry (or its box parts) with the owner's offset applied. `auto` answers
    triangles-v1 up to 1 MB, else an indexed GLB."""
    head = scene(db, scene_id)
    if not any(v.version == version for v in status(db, head).versions):
        raise NotFoundError("Agent model", version)
    obj = next((o for o in model(scene_id, version, db).objects if o.key == key), None)
    if obj is None:
        raise NotFoundError("Agent model object", key)
    mesh = model_geometry.shown(obj)
    headers = {"X-Mesh-Frame": "place", "Cache-Control": "private, max-age=3600"}
    if kind == "glb" or (kind == "auto" and 48 * len(mesh.faces) > model_geometry.TRIANGLES_CAP):
        return Response(model_geometry.glb(mesh), media_type="model/gltf-binary", headers=headers)
    headers["X-Mesh-Format"] = "triangles-v1"
    return Response(
        model_geometry.triangles_v1(mesh), media_type="application/octet-stream", headers=headers
    )
