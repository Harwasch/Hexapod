"""Organization operations under the selected X-Organization."""

from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import AwareDatetime

from app.api.v1.account import SignedIn
from app.schemas import organizations as schema
from app.services.errors import NotFoundError

router = APIRouter(tags=["organizations"])


@router.get("/people/me")
def profile(caller: SignedIn) -> schema.MyProfile:
    raise NotFoundError("organization", "")


@router.patch("/people/me")
def edit_profile(caller: SignedIn, value: schema.NameInput) -> schema.PersonRead:
    raise NotFoundError("organization", "")


@router.get("/organizations")
def organizations(caller: SignedIn) -> list[schema.OrganizationRead]:
    raise NotFoundError("organization", "")


@router.post("/organizations")
def create_team(caller: SignedIn, value: schema.NameInput) -> schema.OrganizationRead:
    raise NotFoundError("organization", "")


@router.patch("/organization")
def edit_organization(
    caller: SignedIn, value: schema.OrganizationUpdate
) -> schema.OrganizationRead:
    raise NotFoundError("organization", "")


@router.get("/memberships")
def members(caller: SignedIn) -> list[schema.OrganizationMember]:
    raise NotFoundError("organization", "")


@router.patch("/memberships/{person_id}")
def change_role(
    caller: SignedIn, person_id: UUID, value: schema.RoleChange
) -> schema.OrganizationMember:
    raise NotFoundError("organization", "")


@router.delete("/memberships/{person_id}", status_code=204)
def remove_member(caller: SignedIn, person_id: UUID) -> None:
    raise NotFoundError("organization", "")


@router.post("/organization/leave", status_code=204)
def leave(caller: SignedIn) -> None:
    raise NotFoundError("organization", "")


@router.get("/invites")
def invites(caller: SignedIn) -> list[schema.OrganizationInviteRead]:
    raise NotFoundError("organization", "")


@router.post("/invites")
def invite(caller: SignedIn, value: schema.InvitationInput) -> schema.OrganizationInviteRead:
    raise NotFoundError("organization", "")


@router.post("/invites/{invite_id}/resend")
def resend(caller: SignedIn, invite_id: UUID) -> schema.OrganizationInviteRead:
    raise NotFoundError("organization", "")


@router.delete("/invites/{invite_id}", status_code=204)
def revoke_invite(caller: SignedIn, invite_id: UUID) -> None:
    raise NotFoundError("organization", "")


@router.post("/invites/accept")
def accept_invite(caller: SignedIn, value: schema.RedeemToken) -> schema.OrganizationRead:
    raise NotFoundError("organization", "")


@router.get("/places/{scene_id}/shares")
def shares(caller: SignedIn, scene_id: UUID) -> list[schema.PlaceShareRead]:
    raise NotFoundError("organization", "")


@router.post("/places/{scene_id}/shares")
def share_place(
    caller: SignedIn, scene_id: UUID, value: schema.ShareByEmail
) -> schema.PlaceShareRead:
    raise NotFoundError("organization", "")


@router.post("/places/{scene_id}/links")
def create_link(
    caller: SignedIn, scene_id: UUID, value: schema.LinkInput
) -> schema.IssuedShareLink:
    raise NotFoundError("organization", "")


@router.delete("/places/{scene_id}/shares/{share_id}", status_code=204)
def revoke_share(caller: SignedIn, scene_id: UUID, share_id: UUID) -> None:
    raise NotFoundError("organization", "")


@router.post("/shares/open")
def open_link(value: schema.RedeemToken) -> schema.SharedSession:
    raise NotFoundError("organization", "")


@router.get("/activity")
def activity(
    caller: SignedIn,
    action: str | None = None,
    actor_id: UUID | None = None,
    target_id: UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    before: int | None = None,
) -> list[schema.ActivityRead]:
    raise NotFoundError("organization", "")


@router.get(
    "/activity.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def activity_csv(
    caller: SignedIn,
    action: str | None = None,
    actor_id: UUID | None = None,
    target_id: UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
) -> Response:
    raise NotFoundError("organization", "")


@router.get("/entitlements")
def entitlements(caller: SignedIn) -> schema.Entitlements:
    raise NotFoundError("organization", "")
