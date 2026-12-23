"""Serialize one modeling job per place. The room is only a fan-out channel."""

from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import DbSession
from app.api.v1.scenes import append, operator, scene
from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.models.scene_library import LibraryEntry
from app.schemas import modeling as m
from app.schemas.scene import ElementCreate, RevisionCreate, RevisionRead
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.scene_history import MODEL_PREFIX, visible_elements

router = APIRouter(prefix="/scenes/{scene_id}/agent", tags=["scenes"], dependencies=operator)


def status(db: DbSession, head: Scene) -> m.AgentStatus:
    record = db.get(LibraryEntry, (head.id, "agent", "queue", 1))
    state = m.AgentStatus.model_validate(record.data) if record else m.AgentStatus()
    state.agent_enabled = head.agent_enabled
    return state


def enabled_scene(db: DbSession, scene_id: UUID) -> Scene:
    head = scene(db, scene_id, lock=True)
    if not head.agent_enabled:
        raise ConflictError("Scan changed or paused", code="agent_disabled")
    return head


def save(db: DbSession, sid: UUID, state: m.AgentStatus) -> m.AgentStatus:
    db.merge(
        LibraryEntry(
            scene_id=sid,
            kind="agent",
            key="queue",
            version=1,
            data=state.model_dump(mode="json", exclude={"agent_enabled"}),
        )
    )
    db.commit()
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
def read(scene_id: UUID, db: DbSession) -> m.AgentStatus:
    return status(db, scene(db, scene_id))


@router.get("/enabled")
def get_enabled(scene_id: UUID, db: DbSession) -> m.AgentEnabled:
    return m.AgentEnabled(enabled=scene(db, scene_id).agent_enabled)


@router.put("/enabled")
def set_enabled(scene_id: UUID, value: m.AgentEnabled, db: DbSession) -> m.AgentEnabled:
    head = scene(db, scene_id, lock=True)
    head.agent_enabled = value.enabled
    if not value.enabled:
        # Fence even a rapid off/on cycle. Keep pending tasks, scores and reservations.
        state = status(db, head)
        if state.lease:
            state.lease = None
            save(db, scene_id, state)
            return value
    db.commit()
    return value


@router.post("/tasks")
def nudge(scene_id: UUID, value: m.Nudge, db: DbSession) -> m.AgentStatus:
    head = scene(db, scene_id, lock=True)
    state = status(db, head)
    if len(state.tasks) >= 100:
        raise ConflictError("Task queue full")
    state.tasks.append(m.Task(id=uuid4(), text=value.text, due=utcnow()))
    return save(db, scene_id, state)


@router.post("/claim")
def claim(scene_id: UUID, value: m.Claim, db: DbSession) -> m.AgentStatus:
    head = enabled_scene(db, scene_id)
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
    state.steps = [*state.steps[-31:], value]
    return save(db, scene_id, state)


@router.get("/versions/{version}")
def model(scene_id: UUID, version: int, db: DbSession) -> m.ModelDraft:
    scene(db, scene_id)
    record = db.get(LibraryEntry, (scene_id, "agent", "model", version))
    if not record:
        raise NotFoundError("Agent model", version)
    return m.ModelDraft.model_validate(record.data)


def publish(
    db: DbSession,
    head: Scene,
    state: m.AgentStatus,
    draft: m.ModelDraft,
    region: str,
    restored: int | None = None,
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
    result = []
    for key in changed + removed:
        eid = MODEL_PREFIX + key
        expected = active[eid].version if eid in active else 0
        if key in removed:
            write = RevisionCreate(op="remove", id=eid, expected_version=expected)
        else:
            obj = proposed[key]
            write = RevisionCreate(
                op="upsert",
                expected_version=expected,
                preview_base64=obj.mesh_base64,
                element=ElementCreate(
                    id=eid,
                    class_name=obj.name,
                    layer="agent/" + obj.stage,
                    pose=obj.parts[0].pose,
                    bounds=obj.bounds,
                    parts=obj.parts,
                    provenance="inferred",
                    evidence_refs=[f"agent/{obj.mesh_format}", *draft.evidence]
                    if obj.mesh_base64
                    else draft.evidence,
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
    state.versions = [*state.versions[-49:], info]
    save(db, head.id, state)
    return m.Publication(version=info, revisions=result)


def clears_repeat_noise(stored: m.Metrics, repeated: m.Metrics, candidate: m.Metrics) -> bool:
    """Use the two persisted measurements of the identical parent on these cameras.

    A candidate must beat both measurements without any regression. Require at
    least one gain over the stored parent larger than that metric's observed
    run-to-run spread. No device-specific epsilon or slack for regressions.
    """
    return candidate.improves(stored) and any(
        abs(new - old) > abs(repeat - old)
        for old, repeat, new in (
            (stored.psnr, repeated.psnr, candidate.psnr),
            (stored.lpips, repeated.lpips, candidate.lpips),
            (stored.depth_mm, repeated.depth_mm, candidate.depth_mm),
        )
    )


@router.post("/versions")
def commit(scene_id: UUID, value: m.ModelDraft, db: DbSession) -> m.Publication:
    head = enabled_scene(db, scene_id)
    state = status(db, head)
    lease = owner(db, head, state, value.lease)
    if (
        not value.approved
        or value.author == value.reviewer
        or not value.score.improves(value.before)
    ):
        raise ConflictError("Independent review and strict improvement required")
    if state.versions:
        last = state.versions[-1]
        old = model(scene_id, last.version, db)
        if set(old.held) == set(value.held) and not clears_repeat_noise(
            old.score, value.before, value.score
        ):
            raise ConflictError("No improvement beyond measured parent variation")
        if set(old.held) & set(value.evidence) or set(old.evidence) & set(value.held):
            raise ConflictError("Evidence changed partition")
    return publish(db, head, state, value, lease.region)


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
