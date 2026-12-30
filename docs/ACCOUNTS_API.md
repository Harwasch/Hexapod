# Teloverse organizations API

With `ORGANIZATIONS=true`, use `/api/v1`, the existing customer bearer and JSON.
Keep the existing `GET /me` and `POST /me/age` sign-in flow. Use the generated
`@twin/contracts` types for response fields. Roles are lowercase. A successful
selection with `X-Organization: <uuid>` persists for subsequent requests.
Send it explicitly on organization requests to keep tabs independent. A missing
membership returns 404, insufficient role 403, conflicting changes 409.

- `GET /people/me` returns MyProfile including the current organization.
  `PATCH /people/me` takes `{name}`. `GET /organizations` lists memberships.
  `POST /organizations` takes `{name}` and selects the new team.
  Owners can `PATCH /organization` with `{name?, linksAllowed?}`.
- Owners and Admins use `GET /memberships`, `PATCH /memberships/{person_id}`
  with `{role}`, or DELETE that path. `POST /organization/leave` leaves a team.
  Use `GET /invites`, `POST /invites` with `{email, role}`,
  `POST /invites/{invite_id}/resend` or `DELETE /invites/{invite_id}`.
  After sign-in, `POST /invites/accept` with `{token}` selects the team.
- Editors and above use `GET /places/{scene_id}/shares`, POST there with
  `{email, role}` (viewer or editor), or POST to `/places/{scene_id}/links`
  with `{expiresAt}` (ISO timestamp with offset). DELETE
  `/places/{scene_id}/shares/{share_id}` revokes either. Email recipients use the
  place URL while signed in, without an organization header. For links, send the
  one-time token to `POST /shares/open` as `{token}` without credentials.
  Use the returned bearer only for reads of the returned scene. Keep tokens out of
  query strings, logs and sign-in redirects. Use URL fragments and clear on receipt.
- Owners and Admins use `GET /activity` (newest 100, pass last id as `before`)
  or `GET /activity.csv`. Both take optional `action`, `actor_id`, `target_id`,
  `since` inclusive and `until` exclusive (timestamps with offsets).
- `GET /entitlements` returns the current plan and limits. Null means uncapped.
  No prices or payment actions are implied.
