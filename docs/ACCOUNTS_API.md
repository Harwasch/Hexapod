# Teloverse organizations API

Use the customer bearer and JSON under `/api/v1` with `ORGANIZATIONS=true`.
The switch defaults to off. Keep the existing `GET /me` and `POST /me/age`
flow, including for people entering through a shared place. Use the generated
`@twin/contracts` types and lowercase role values. An explicit
`X-Organization: <uuid>` selects a membership for one request. Send it on every
request for a selected team, including media fetches and requests for room grants.
The website remembers the selection per person in tab storage, validates it on
reload and clears it on sign-out or loss of membership. Expect 403 for
insufficient role, 404 for unavailable resources, 409 for conflicts and 429 for limits.

Without a header, lists and new places use `homeOrganizationId`. This is the
person's legacy account, or the founder account for a founder with no personal
binding. The last selection is only a display preference. An existing object
can select its own organization for a headerless request. This includes
`placeId`, a pairing code, a scan, its bundle and its capture. The API checks
membership and the action's required role there. An explicit selection must
match. Phone history and storage checks can also include explicitly submitted
scan and capture IDs the person and installation may access. An installation
alone lists only home visits.

If the selected team returns 404 when opening a place, the website retries the
read once without the header. A successful direct read scopes subsequent requests
for that place, including room grants, media, edits and uploads. The list keeps
its team selection. Opening another place starts with its own lookup. Writes are
never retried under a different selection.

## People and teams

- `GET /people/me` returns MyProfile with the current organization.
  Use its `homeOrganizationId` as `X-Organization` for personal deletion.
  `PATCH /people/me` takes `{name}`. `GET /organizations` lists memberships.
  `POST /organizations` takes `{name}` and returns the new team.
  Owners can `PATCH /organization` with `{name?, linksAllowed?, maxLinkDays?}`.
- Owners and Admins use `GET /memberships`, `PATCH /memberships/{person_id}`
  with `{role}`, or DELETE that path. Only Owners can change or grant ownership.
  `POST /organization/leave` leaves a team. The last Owner must stay unless the
  team is suspended. A suspended principal cannot leave their own home.
  The last founder Owner must transfer first. A team losing its last Owner
  involuntarily or during suspension is flagged for staff if live members remain.
  An empty team enters its seven-day deletion window, including when discovered
  by the nightly retention pass.
  A departing or demoted personal principal keeps a separate home, and the
  original organization becomes a team without moving its places.
- Owners and Admins use `GET /invites`, `POST /invites` with `{email, role}`,
  `POST /invites/{invite_id}/resend` or `DELETE /invites/{invite_id}`.
  A resend of an active invitation keeps the same link and seven-day deadline.
  Changing the role or renewing after expiry issues a new link. Read `#invite=<token>` once,
  clear the fragment, then sign in with a matching verified address.
  The website keeps the pending invitation in tab storage for up to ten minutes
  during Google sign-in. Confirm with Accept. `POST /invites/accept` with
  `{token}` returns the joined team.
  Removal and demotion also revoke the member's pending invitations and place keys.
- A team Owner can `POST /organization/transfer` with `{personId}` to promote
  another member and become Admin atomically. A team Owner can also
  `DELETE /organization`. Both require a sign-in within five minutes.
  Creating a team, changing ownership and website account deletion also
  require recent sign-in. See the verification flow below.
- Deletion returns 202 with `{purgeAfter}`. Use `GET /organizations` from an active
  membership to find pending teams as Owner. Send the pending team's header to
  `POST /organization/cancel-deletion` within seven days. This restores the places
  deleted with the team. Keys and support grants stay revoked. Personal account
  deletion uses `DELETE /me` with the personal home selected. The response
  `409 ownership_required` lists teams where a decision is required. Each
  `teams[]` has `organizationId`, `name` and `members[]` with `personId`, `name`,
  nullable `email` and `role` (Admins first). Retry with `{teams: [...]}` and one
  `{organizationId, action: "delete"}` or
  `{organizationId, action: "transfer", personId}` per team. The new Owner
  must be another live member with an email address. The API commits the change
  before attempting to send mail. Delivery failure leaves the transfer in effect.
  A concurrent membership change can return 409. Refresh the list before retrying.
  Existing team deletion schedules do not block this request.
- A suspended customer can still delete their account. Cancelling within seven
  days restores the personal home with its suspension intact and only the places
  deleted with it. In other organizations, returning Viewers, Editors and Admins
  keep their roles. Former Owners return as Viewers. Transfers stand.

- With Teams alone a bodyless, headerless `DELETE /me` for an unshared account
  accepts the existing customer bearer. A shared exit requiring renewed proof
  returns 403 with `delete_on_web`. A pending decision returns 409 with website
  guidance. Send the home header on the website to retrieve the choices.
- With Teams disabled, account deletion ends the person's memberships and
  keeps shared organizations. A shared personal home becomes a team. A team
  left without an Owner is marked for recovery. Before purging a scheduled
  account or its places, the worker checks membership under the account lock.
  An explicit Owner decision to delete a team still applies.

## Recent sign-in

With managed sign-in, a verified integer `auth_time` within five minutes is
accepted with up to ten seconds of forward clock skew. Token issuance time
does not count. On `403 fresh_sign_in`, send a sign-in code to the verified
address. Post `{otp, action}` to `POST /me/verify` with the customer bearer. The API
checks the code at the configured service and ends the extra session. Keep
the returned `proof` in memory and repeat the action with `X-Sign-In-Proof`.
Use `new_team`, `transfer`, `delete_team`, `member_change` or `delete_account`.
The proof is good for one successful action of that kind by this principal
and person within five minutes. Keep it for the ownership choices response.
A refused action leaves the proof usable. With Teams off the route is absent
and the header is ignored. For `409 shared_organization`, choose a new Owner
or explicitly delete the team. For an incorrect code
(422), retry. After three incorrect attempts request a new code (403).
Wait on 429 and retry on 503. For `verify_email`, verify the address first.
Self-hosted sign-in uses its own session checks.

## Places

- Editors and above use `GET /places/{scene_id}/shares` or POST there with
  `{email, role}` (viewer or editor). The response includes `delivery`. A configured
  relay gets a link to `/scene.html#<scene_id>`. Email grants stay outside the
  organization list. With `unconfigured`, send that link separately.
  Recipients open that place while signed
  in with their verified address, without the organization header. A direct
  share alone never allows deleting or restoring the whole place. Hide the
  deleted-places list for Viewers.
- `POST /places/{scene_id}/links` takes `{days?}`. Offer 7 (default), 30, 90 or
  365 up to the organization's `maxLinkDays` (default 90). Lowering the maximum
  shortens remaining lifetimes. Keep tokens in fragments and clear on receipt.
  Never include them in logs, query strings or sign-in redirects.
- Send `{token}` without credentials to `POST /shares/open` on each opening.
  Each device receives a separate read-only bearer for the returned scene.
  Links are reusable until expiry or revocation. The endpoint accepts up to
  1024 bytes and limits requests per client.
- `DELETE /places/{scene_id}/shares/{share_id}` revokes an email grant or
  a link and all its sessions. Turning off links also revokes view keys,
  including camera codes with view access. A suspended organization is
  read-only and its links and place keys stop working.
- Scene history and agent model reads omit deleted scan references.
  `VisibleModel` can have empty evidence, held and samples arrays.

## Scan requests

Editors and above can submit `POST /scan-requests` and use
`POST /scan-requests/video` and `POST /scan-requests/video/finish`.
Viewers can also call `POST /scan-requests/video/status`. Send the original
video token in the body for all three video operations. Signed-in requests
must use the submitting organization. The visitor form and the private
phone upload link still work without sign-in. Only the operator can list
requests. Suspended or deleted organizations' requests are unavailable.

At final erasure, requests follow the submitting organization or person.
Unbound visitor requests match the person's email. The purge ends unfinished
uploads and deletes the stored video before issuing the receipt.

## Activity and limits

Owners and Admins use `GET /activity` (newest 100, pass last id as `before`)
or `GET /activity.csv`. Both take optional `action`, `actor_id`, `target_id`,
`since` inclusive and `until` exclusive (timestamps with offsets).
Link opens count once per link and UTC day for the same actor, IP and browser
family. Visitors sharing those attributes can count as one.

`GET /entitlements` returns the selected organization's plan and limits.
Null means uncapped. Team ownership uses the person's home plan (`ownedTeams`,
default 3). Builds count against both personal and organization budgets.

Staff handle reports and scan requests under data rights. Account erasure
also removes the associated requests and uploads described above.

## Activation

From `apps/api`, run `uv run alembic upgrade head` and follow the
[activity role setup](../apps/api/scripts/audit_roles.md). Stop legacy identity
writes before the last sync. Run `uv run python -m app.scripts.sync_organizations --dry-run`,
then `--apply`, and repeat the dry run. Startup with organizations enabled
requires zero pending identity bindings. Founder configuration is reconciled
by sync and on sign-in. Sync binds earlier place keys to an eligible principal
or unique founder Owner. While organizations are off, sync reports unbound keys
and leaves them usable. After activation they cannot authenticate. An enabled
sync retires unresolved keys. Guest keys remain separate. Off preserves legacy
account erasure at the next eligible purge. On gives people seven days.

Configure `INVITE_SMTP_HOST`, `INVITE_SMTP_PORT`, `INVITE_FROM` and an HTTPS
`PUBLIC_WEB_BASE` for a mail service with implicit TLS. Set `INVITE_SMTP_USER` and
`INVITE_SMTP_PASSWORD` together when it asks for a login. Development uses
a console sender for diagnostics only. Invitations require delivery. Delivery budgets per rolling day are
`INVITE_ORGANIZATION_PER_DAY` (100), `INVITE_SENDER_PER_DAY` (30) and
`INVITE_ADDRESS_PER_DAY` (10), including resends, refusals and place mail.

The grant and attempt commit before SMTP. On a definite refusal, the API
undoes the unchanged grant and returns `409 delivery_refused`. With an
uncertain handoff, the grant stays active. Invitations return
`409 delivery_unknown` and place shares return `delivery: unknown`. A relay
acknowledgement gives `delivery: sent` for place shares. Check the list before
retrying. Revoke an invitation to cancel all copies.

Invitation links use a keyed digest of the grant and deadline. Keep the API
write key consistent across machines. Acceptance checks the stored hash, so
key rotation alone leaves outstanding invitations valid. Resending a link
issued under another key or by an earlier release replaces that link.

Ownership notices use the same sender. A pending notice is a random ID on the
membership. The delivery worker can retry with
`invite_mail.retry_ownership(db, settings, invite_mail.configured(settings))`
in a dedicated session. It uses the current address of a live Owner. Use one
retry worker. A failed acknowledgement can cause a repeated notice.
Staff deletion uses `account_deletion.request_involuntary` with the authenticated
staff ID and a reason of `scim`, `suspension` or `customer_request`.

## Draw and release corrections

The room worker alone uses `GET /scenes/{scene_id}/draw/snapshot` and
`GET /scenes/{scene_id}/draw/cleanup`. Both require an active founder place.
Customer snapshots retain the recorded camera poses. A place Editor can
release a manual calibration for automatic registration by sending
`method: "T2/retry"`, `registration: "lost"` and the current `expectedVersion`
on the calibration update.

Staff can preview an older mesh correction with
`uv run python -m app.scripts.photo_poses --job <uuid>` from `apps/api`.
Use `--apply` to write or `--undo --apply` to remove the correction.
Keep each command within one organization. Applied changes appear in
activity as `scan.poses.corrected` and `scan.poses.removed`.
