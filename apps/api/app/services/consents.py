"""A decision is current only for the exact document and version shown."""

from typing import Literal
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, Membership, Person
from app.models.agent_run import AgentRun
from app.models.base import utcnow
from app.models.privacy import AgentPermission, Consent, RunPermission
from app.models.scene import Scene
from app.services import audit
from app.services.errors import ConflictError, ForbiddenError

PROVIDER = "Anthropic"
OPENAI = "OpenAI"
DRAW_PROVIDER = "World Labs"
RECORDING = "Recording"
Purpose = Literal["modeling", "alerts"]


def current(db: Session, person: UUID | None, document: str, version: str) -> Consent | None:
    if not person or not version:
        return None
    return db.scalar(
        select(Consent).where(
            Consent.person_id == person,
            Consent.document == document,
            Consent.version == version,
            Consent.withdrawn_at.is_(None),
        )
    )


def pending(db: Session, settings: Settings, person: UUID) -> list[dict[str, str]]:
    if not settings.legal_live:
        return []
    docs = {"Terms": settings.terms_version, "Privacy": settings.privacy_version}
    if not all(docs.values()):
        raise ConflictError("Documents unavailable.")
    return [
        {"document": name, "version": version, "path": "/" + name.lower()}
        for name, version in docs.items()
        if not current(db, person, name, version)
    ]


def decide(
    db: Session, org: UUID, person: UUID, document: str, version: str, surface: str, enabled: bool
) -> None:
    if enabled and not version:
        raise ConflictError("Document unavailable.")
    previous = db.scalar(
        select(Consent)
        .where(
            Consent.person_id == person,
            Consent.document == document,
            Consent.withdrawn_at.is_(None),
        )
        .with_for_update()
    )
    if previous:
        if enabled and previous.version == version:
            return
        previous.withdrawn_at = utcnow()
        audit.record(db, org, "consent.withdrawn", previous.id)
        if document == PROVIDER:
            from app.services import agent_runs

            for scene in db.scalars(
                select(Scene)
                .join(AgentPermission)
                .where(
                    AgentPermission.consent_id == previous.id, AgentPermission.purpose == "modeling"
                )
                .with_for_update()
            ):
                scene.agent_enabled = False
                agent_runs.cancel_place(db, scene.id)
            db.execute(delete(AgentPermission).where(AgentPermission.consent_id == previous.id))
        db.flush()
    if enabled:
        row = Consent(person_id=person, document=document, version=version, surface=surface)
        db.add(row)
        db.flush()
        audit.record(db, org, "consent.given", row.id)


def permitted(
    db: Session, settings: Settings, scene_id: UUID, *, purpose: Purpose = "modeling"
) -> bool:
    if not settings.rights:
        return True
    actor = db.info.get("audit") or {}
    if actor.get("actor_kind") == "person" and not current(
        db, actor["actor_id"], PROVIDER, settings.provider_version
    ):
        return False
    return bool(
        settings.provider_version
        and db.scalar(
            select(Consent.id)
            .join(AgentPermission)
            .join(Scene)
            .join(Account, Account.id == Scene.owner_id)
            .join(Person, Person.id == Consent.person_id)
            .join(
                Membership,
                (Membership.person_id == Person.id) & (Membership.account_id == Scene.owner_id),
            )
            .where(
                Scene.id == scene_id,
                AgentPermission.purpose == purpose,
                Account.deleted_at.is_(None),
                Account.suspended_at.is_(None),
                Scene.deleted_at.is_(None),
                Consent.withdrawn_at.is_(None),
                Consent.version == settings.provider_version,
                Consent.document == PROVIDER,
                Person.deleted_at.is_(None),
                Membership.role.in_(("owner", "admin", "editor")),
            )
        )
    )


def home_review(db: Session, settings: Settings, scene_id: UUID) -> bool:
    # The home runner always sends a second review. Use the same person's
    # decision as the modeling permission, even when a worker makes the call.
    person = db.scalar(
        select(Consent.person_id)
        .join(AgentPermission)
        .where(AgentPermission.scene_id == scene_id, AgentPermission.purpose == "modeling")
    )
    return current(db, person, OPENAI, settings.openai_version) is not None


def bind(
    db: Session,
    settings: Settings,
    person: UUID | None,
    scene_id: UUID,
    *,
    purpose: Purpose = "modeling",
) -> None:
    consent = current(db, person, PROVIDER, settings.provider_version)
    if not consent:
        raise ForbiddenError("Provider consent required.")
    db.merge(AgentPermission(scene_id=scene_id, purpose=purpose, consent_id=consent.id))
    db.flush()
    if not permitted(db, settings, scene_id, purpose=purpose):
        raise ForbiddenError("Provider unavailable.")


def record_guest(db: Session, settings: Settings, scene: UUID, surface: str) -> None:
    if not settings.rights:
        return
    previous = db.scalar(
        select(Consent)
        .where(
            Consent.guest_id == scene, Consent.document == RECORDING, Consent.withdrawn_at.is_(None)
        )
        .with_for_update()
    )
    if previous:
        if previous.version == settings.recording_version:
            return
        previous.withdrawn_at = utcnow()
        db.flush()
    db.add(
        Consent(
            guest_id=scene, document=RECORDING, version=settings.recording_version, surface=surface
        )
    )


def phone_question(db: Session, settings: Settings, capture: UUID, version: str | None) -> None:
    """A guest grants one request on this phone capture, never an ongoing permission."""
    if not settings.provider_version or version != settings.provider_version:
        raise ForbiddenError("Anthropic consent required.")
    db.add(Consent(guest_capture_id=capture, document=PROVIDER, version=version, surface="phone"))


def draw_allowed(
    db: Session, settings: Settings, scene_id: UUID, request: dict[str, object]
) -> bool:
    """Only the original decision can authorize a queued Atlas job."""
    if not settings.rights or request["model"] != "atlas":
        return True
    decision = request.get("draw_consent")
    if not isinstance(decision, str) or not settings.draw_provider_version:
        return False
    return bool(
        db.scalar(
            select(Consent.id)
            .join(Person, Person.id == Consent.person_id)
            .join(Membership, Membership.person_id == Person.id)
            .join(Scene, Scene.owner_id == Membership.account_id)
            .where(
                Scene.id == scene_id,
                Membership.role.in_(("owner", "admin", "editor")),
                Person.deleted_at.is_(None),
                Consent.id == UUID(decision),
                Consent.document == DRAW_PROVIDER,
                Consent.version == settings.draw_provider_version,
                Consent.withdrawn_at.is_(None),
            )
        )
    )


def authorize_stage(db: Session, settings: Settings, run: AgentRun, person: UUID | None) -> None:
    """Only the person starting this run can opt it into the finishing stage."""
    if settings.rights and run.route == "ours":
        choice = current(db, person, OPENAI, settings.openai_version)
        if choice:
            db.add(RunPermission(run_id=run.id, consent_id=choice.id))


def openai_allowed(db: Session, settings: Settings, run: AgentRun) -> bool:
    if not settings.rights:
        return True
    if not settings.openai_version or run.route != "ours":
        return False
    return bool(
        db.scalar(
            select(RunPermission.run_id)
            .join(Consent)
            .join(Person, Person.id == Consent.person_id)
            .join(Membership, Membership.person_id == Person.id)
            .join(Account, Account.id == Membership.account_id)
            .join(Scene, Scene.owner_id == Account.id)
            .where(
                RunPermission.run_id == run.id,
                Consent.document == OPENAI,
                Consent.version == settings.openai_version,
                Consent.withdrawn_at.is_(None),
                Person.deleted_at.is_(None),
                Membership.role.in_(("owner", "admin", "editor")),
                Account.id == run.owner_id,
                Account.deleted_at.is_(None),
                Account.suspended_at.is_(None),
                Scene.id == run.scene_id,
                Scene.deleted_at.is_(None),
            )
        )
    )
