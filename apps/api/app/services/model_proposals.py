"""A proposal from a customer's own agent, judged and committed through the ratchet.

The order matters, because the judge costs money and takes long:
1. Under the place lock: the agent switch, no runner lease in flight, the object ids
   (`model_edits.carry`), a judge connected, and the scan's 500-cent reserve, which is
   charged before the judge runs, like the runner's `reserve` step. Then unlock.
2. The judge measures the parent model (with the owner's edits) and the candidate on
   the held-out cameras. Its renders and error maps are stored and recorded as the
   place's latest feedback whether or not the proposal wins.
3. The same `assess` as `POST /agent/versions`: a gain beyond noise and no metric
   worse beyond it. Then, under the lock again, the agent switch, the lease, the
   evidence partition and the parent (`publish` refuses a model head that moved).

The author is always "customer" and the reviewer the judge, both set here: nothing the
caller sends can approve its own proposal.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from threading import BoundedSemaphore
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.models.scene_library import LibraryEntry
from app.schemas import modeling as m
from app.schemas.base import CamelModel
from app.services import model_edits, place_frames
from app.services.errors import ConflictError
from app.services.model_judge import FrameRef, Judge, JudgeRequest, JudgeResult, Region, check
from app.services.model_ratchet import assess
from app.services.scene_history import hidden_publishers, publisher
from app.storage import ObjectStorage

RESERVE_CAP = 500
#: Judgements one API process holds open at once. Each keeps a thread and its frames.
JUDGING = BoundedSemaphore(2)


class Proposal(CamelModel):
    committed: bool
    version: int | None = None
    reason: str | None = None
    before: m.Metrics
    score: m.Metrics
    comparison: m.Comparison
    worst_regions: list[Region]
    cost_cents: int
    judge_run: UUID
    #: The commit check's notes (e.g. movable objects overlapping > 1 cm); not refusals.
    warnings: list[str] = []


def budget_key(db: Session, scene_id: UUID) -> str:
    """The runner's reserve key: the place's latest scan, else the place itself."""
    scan = db.scalar(
        select(SceneScan.id)
        .where(SceneScan.scene_id == scene_id, SceneScan.deleted_at.is_(None))
        .order_by(SceneScan.started_at.desc(), SceneScan.id.desc())
        .limit(1)
    )
    return str(scan or scene_id)


def _ready(db: Session, scene_id: UUID) -> tuple[Scene, m.AgentStatus]:
    from app.api.v1.modeling import enabled_scene, status

    head = enabled_scene(db, scene_id)
    state = status(db, head)
    if state.lease and state.lease.expires > utcnow():
        raise ConflictError("The modeling worker is running here", code="agent_busy")
    return head, state


@contextmanager
def _slot() -> Iterator[None]:
    if not JUDGING.acquire(blocking=False):
        raise ConflictError("The judge is busy; try again in a minute", code="judge_busy")
    try:
        yield
    finally:
        JUDGING.release()


def _refs(db: Session, scene_id: UUID, frames: list[place_frames.Frame]) -> list[FrameRef]:
    from app.api.v1.scenes import preview_pixels, visible_preview

    return [
        FrameRef(
            id=f.id,
            version=f.version,
            pose=f.pose,
            pixels=preview_pixels(db, visible_preview(db, scene_id, f.version)),
        )
        for f in frames
    ]


def _partition(latest: m.StoredModel | None, train: list[str], held: list[str]) -> None:
    if latest and (set(latest.held) & set(train) or set(latest.evidence) & set(held)):
        raise ConflictError("Evidence changed partition")


def _store(
    db: Session,
    storage: ObjectStorage,
    scene_id: UUID,
    run: UUID,
    result: JudgeResult,
    at: datetime,
) -> None:
    """Renders under the place's private agent prefix; error maps under its MCP prefix."""
    renders = []
    for i, pair in enumerate(result.renders):
        base = f"scenes/{scene_id}/agent/judge/{run}/{i}"
        storage.put_object(base + "-photo.jpg", pair.photo, "image/jpeg")
        storage.put_object(base + "-render.jpg", pair.render, "image/jpeg")
        renders.append(
            {"ref": pair.ref, "photo": base + "-photo.jpg", "render": base + "-render.jpg"}
        )
    overlays = []
    for i, png in enumerate(result.overlays):
        key = f"{place_frames.prefix(scene_id)}feedback/{run}/{i}.png"
        storage.put_object(key, png, "image/png")
        overlays.append(key)
    data = {
        "at": at.isoformat(),
        "renders": renders,
        "overlays": overlays,
        "regions": [r.model_dump(mode="json", by_alias=True) for r in result.regions],
    }
    db.merge(
        LibraryEntry(scene_id=scene_id, kind="agent", key=f"judge/{run}", version=1, data=data)
    )
    db.merge(
        LibraryEntry(
            scene_id=scene_id, kind="agent", key="feedback", version=1, data={"run": str(run)}
        )
    )


def propose(
    db: Session,
    storage: ObjectStorage,
    judge: Judge,
    scene_id: UUID,
    objects: list[m.ObjectModel],
    note: str = "",
    on_reserve: Callable[[int], None] | None = None,
) -> Proposal:
    with _slot():
        return _propose(db, storage, judge, scene_id, objects, note, on_reserve)


def _propose(
    db: Session,
    storage: ObjectStorage,
    judge: Judge,
    scene_id: UUID,
    objects: list[m.ObjectModel],
    note: str,
    on_reserve: Callable[[int], None] | None,
) -> Proposal:
    from app.api.v1.modeling import model, publish, save

    head, state = _ready(db, scene_id)
    window = place_frames.frames(db, scene_id)
    train = [f for f in window if not f.held]
    held = [f for f in window if f.held]
    if not train or not held:
        raise ConflictError("The place needs training and held-out frames first", code="no_frames")
    parent = state.versions[-1].version if state.versions else 0
    old = model(scene_id, parent, db) if parent else None
    candidate = model_edits.carry(old.objects if old else [], objects)
    if not judge.available:
        raise ConflictError("The hosted judge is not connected yet", code="judge_unavailable")
    held_refs = [f.id for f in held]
    _partition(old, [f.id for f in train], held_refs)  # Before it costs anything.
    key = budget_key(db, scene_id)
    cents = judge.cents
    if not 1 <= cents <= RESERVE_CAP or state.reserved_cents.get(key, 0) + cents > RESERVE_CAP:
        raise ConflictError("Scan budget exhausted", code="budget_exhausted")
    state.reserved_cents[key] = state.reserved_cents.get(key, 0) + cents
    save(db, scene_id, state)  # commits: the reserve stands even if the judge fails
    if on_reserve:
        on_reserve(cents)

    request = JudgeRequest(
        scene_id=scene_id,
        train=[] if old else _refs(db, scene_id, train),
        held=_refs(db, scene_id, held),
        old=[o.model_dump(mode="json", by_alias=True) for o in old.objects] if old else [],
        new=[o.model_dump(mode="json", by_alias=True) for o in candidate],
    )
    # Judging takes minutes: hold no database connection or loaded frame meanwhile.
    db.commit()
    db.expunge_all()
    result = judge.evaluate(request)
    try:
        check(result, held_refs)
        decision = assess(result.samples, held_refs)
    except (ValueError, OverflowError, KeyError, TypeError) as exc:
        raise ConflictError(f"The judge answered unusably: {exc}", code="judge_failed") from exc
    if decision.before != result.before or decision.score != result.score:
        raise ConflictError("Inconsistent judge measurements", code="judge_failed")
    run = uuid4()
    _store(db, storage, scene_id, run, result, utcnow())
    db.commit()
    answer: dict[str, Any] = dict(
        before=decision.before,
        score=decision.score,
        comparison=decision.comparison,
        worst_regions=result.regions,
        cost_cents=cents,
        judge_run=run,
    )
    if not decision.improved:
        return Proposal(
            committed=False,
            reason="No improvement beyond measured noise, or a metric regressed",
            **answer,
        )
    try:
        head, state = _ready(db, scene_id)
        latest = model(scene_id, state.versions[-1].version, db) if state.versions else None
        _partition(latest, [f.id for f in train], held_refs)
        stored = m.StoredModel(
            lease=None,
            parent=parent,
            author="customer",
            reviewer="judge",
            approved=True,
            evidence=[f.id for f in train],
            held=held_refs,
            before=m.Metrics.model_validate(decision.before),
            score=m.Metrics.model_validate(decision.score),
            samples=[m.CameraSample.model_validate(row) for row in result.samples],
            objects=candidate,
            source=note,
            comparison=m.Comparison.model_validate(decision.comparison),
            judge_run=run,
        )
        published = publish(db, head, state, stored, "mcp")
    except ConflictError as exc:
        db.rollback()
        return Proposal(committed=False, reason=str(exc), **answer)
    return Proposal(
        committed=True,
        version=published.version.version,
        warnings=published.warnings,
        **answer,
    )


def feedback(db: Session, storage: ObjectStorage, scene_id: UUID) -> dict[str, Any]:
    pointer = db.get(LibraryEntry, (scene_id, "agent", "feedback", 1))
    if pointer is None:
        return {"run": None, "worstRegions": [], "overlays": []}
    run = db.get(LibraryEntry, (scene_id, "agent", f"judge/{pointer.data['run']}", 1))
    assert run is not None
    # An error map is drawn over all of a run's photos.
    hidden = hidden_publishers(db, scene_id)
    whole = all(publisher(row["ref"]) not in hidden for row in run.data["renders"])
    overlays = run.data["overlays"] if whole else []
    return {
        "run": pointer.data["run"],
        "at": run.data["at"],
        "worstRegions": run.data["regions"],
        "overlays": [place_frames.signed(storage, scene_id, key) for key in overlays],
        "expiresInSeconds": place_frames.LINK_SECONDS,
    }


def renders(
    db: Session, storage: ObjectStorage, scene_id: UUID, run: UUID | None
) -> list[dict[str, Any]]:
    """The owner's held photo and render pairs for one judge run (no GPU work)."""
    entry = db.get(LibraryEntry, (scene_id, "agent", f"judge/{run}", 1)) if run else None
    if entry is None:
        return []
    root = f"scenes/{scene_id}/agent/judge/{run}/"
    hidden = hidden_publishers(db, scene_id)
    pairs = []
    for row in entry.data["renders"]:
        if publisher(row["ref"]) in hidden:
            continue
        if not (row["photo"].startswith(root) and row["render"].startswith(root)):
            continue
        pairs.append(
            {
                "ref": row["ref"],
                "photoUrl": storage.presign_get(row["photo"], expires_in=place_frames.LINK_SECONDS),
                "renderUrl": storage.presign_get(
                    row["render"], expires_in=place_frames.LINK_SECONDS
                ),
            }
        )
    return pairs
