# Account rules and their tests

The [contract](ACCOUNTS.md) defines the roles. The tables below cover section 1,
section 4 and the entitlements paragraph of section 5. The [inventory](../apps/api/tests/account_rules.jsonl)
pairs each rule with a source change and the exact pytest case that must fail.
A covers the individual permissions and events, B the independent checks at other
points in the request, and C the storage, plan and lifecycle checks. The
[route matrix](../apps/api/tests/organization_routes.txt) records the expected
minimum role and allowed shares, independently of the gate.
[Billing rules](BILLING_RULES.md) covers the rest of section 5 and its rollout checks.

## People, organizations and places

| Rule                                                                                                                                                                                                                          | Checks                                                                                 | Representative test                                                                                                                      |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Accounts remain the tenant. Existing place owners and the columns of places, uploads, sites and land workspaces stay unchanged.                                                                                               | C0–C1                                                                                  | `test_tenant_upgrade`                                                                                                                    |
| People have unique principals, email, name, photo key, age fields, creation and deletion dates. Memberships have person, account, role and join time.                                                                         | C2–C5, C12                                                                             | `test_tenant_upgrade`, `test_identity_membership`                                                                                        |
| Each existing principal is backfilled as Owner. First sign-in creates a person and personal organization together, once.                                                                                                      | C4–C5, A24, A38, C80                                                                   | `test_first_login_serialized`, `test_signup_and_audit_are_atomic`                                                                        |
| Organizations have a name, personal or team kind, suspension fields, settings and plan.                                                                                                                                       | C6–C7, A62                                                                             | `test_tenant_upgrade`, `test_entitlements_and_suspension`                                                                                |
| A person can belong to several organizations. X-Organization selects one. Without it, use home or the named object's membership. Return 404 for nonmembers.                                                                   | A23, A64–A65, B18–B19                                                                  | `test_identity_selection_and_deletion`                                                                                                   |
| Every route has an explicit role. Unlisted operations are denied. The walk checks every route, role, ownership and share combination, including a link and an Editor share.                                                   | A60–A61, C16, C81–C88                                                                  | `test_every_operation_by_role_and_place`, `test_new_route_needs_a_role_entry`                                                            |
| All members can open places. Editors and above can scan, build, edit, restore and delete them, share them and manage place keys.                                                                                              | A60, A78, B11, C16                                                                     | `test_signed_access_by_role`, `test_nested_place`                                                                                        |
| Admins and Owners manage people, invites, support access, activity and billing. Only Owners manage company login, retention, transfers and organization deletion. The walk covers the operations present in this release.     | A60, B38–B45, B53–B60                                                                  | `test_owner_and_admin`, `test_team_lifecycle`                                                                                            |
| Check current membership, deletion and suspension at the gate and again when writing. Serialize invitations and changes to roles and ownership.                                                                               | A10–A11, A62–A63, A69, B18–B21, B79–B88, B97–B104, B125, C52                           | `test_live_token_loses_authority_at_commit`, `test_gate_to_write`, `test_member_lock`                                                    |
| Keep the last active Owner. Admins cannot change an Owner or grant ownership.                                                                                                                                                 | A16, A66–A68, B53–B55, B58–B60, C53–C54                                                | `test_owner_and_admin`, `test_concurrent_owners_and_invites`, `test_only_active_owners_count`                                            |
| A personal principal leaving or losing ownership keeps a home. The previous organization becomes a team. Apply the ownership cap on every path.                                                                               | B41, B54, B56, B63, C35–C36, C45, C71                                                  | `test_departure_converts_personal`, `test_owner_limit`, `test_personal_coownership_counts`                                               |
| Invitations carry email and role. Hash the one-use secret, expire it in seven days and replace it on resend. Allow revocation. Send the same response for existing and new addresses.                                         | A12–A14, A70–A73, B57–B64, C17–C19                                                     | `test_invites`, `test_invite_privacy_and_hashes`, `test_concurrent_accept_remove`                                                        |
| Acceptance requires a verified matching address and a current inviter. Limit sends and resends by organization, sender and address.                                                                                           | A12, A70, A73, A92–A94, B61–B64, B112                                                  | `test_inviter_rechecked`, `test_mail_budget`, `test_budget_lock`                                                                         |
| Email grants bind a verified person to a Viewer or Editor role for one place. Keep lists, people, settings, keys and whole-place deletion private. Binding is atomic. Later reads take no row lock.                           | A5–A9, A15, A17, A75–A77, B3–B8, B65, C66–C68                                          | `test_address_and_target`, `test_shares_and_links`, `test_first_claim`, `test_read_no_lock`                                              |
| View links have 256-bit secrets, hashes, limited lifetimes and a new session on every open. Revocation ends every session. Honor organization limits and suspension.                                                          | A0–A4, A18–A20, A85–A86, A95–A96, A113–A114, B0–B2, B49–B51, B66–B69, C20–C22, C69–C70 | `test_link_policy`, `test_link_ownership`, `test_open_session_checked`, `test_expiry_cleanup`                                            |
| Keep the founder, guest, phone, paired browser, service and place-key flows. Only configuration-derived founder access follows the configured list. Reconcile legacy writes and preserve explicit removals and final erasure. | A22, A80–A82, A91, A100–A103, A105–A109, B25–B36, B89–B93, C55–C65, C89–C96, C101      | `test_config_swap`, `test_legacy_erase`, `test_old_keys`, `test_key_chain`, `test_claimed_key_and_recording` and the existing gate suite |
| Require recent authentication for team creation, deletion and transfers. A personal deletion requests explicit decisions about last ownership. A handover remains in effect after cancellation.                               | A83–A84, A117–A118, B46–B48, B76–B78, B94–B96, C32–C34, E68, C38–C51, C97, C100        | `test_create_proof`, `test_choose_owner`, `test_deleted_team_cancel`, `test_cancel_boundary`                                             |
| Involuntary removal or departure during suspension can leave a team awaiting staff. Keep Admins working. Require a staff reason and a current member for recovery.                                                            | B14, C37, C41–C45, C72, C79, C98–C99, C102–C103                                        | `test_staff_recovery`, `test_no_staff_override_while_off`                                                                                |

## Activity

| Rule                                                                                                                                                                                 | Checks                                      | Representative test                                                                                                 |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Record organization, person, key, staff or system actor, action, target, IP, browser family, timestamp and small content-free detail.                                                | A21, A46, A97, B106–B110, C11               | `test_activity_query`, `test_camera_actor`, `test_system_key_lifecycle`, `test_activity_is_scoped_and_content_free` |
| The app role can append and read. Only the retention role can delete. Updates and truncation are blocked.                                                                            | C8–C10                                      | `test_tenant_upgrade`, `test_audit_roles`                                                                           |
| Record people, roles, invitations, grants, links, keys, settings, support, exports, deletion and staff actions in the change transaction. Record one link visit per visitor and day. | A25–A59, A86, A110–A112, A142–A151, C72–C76 | `test_audit_lifecycle`, `test_team_key_revocation_atomic`, `test_visitor_days`, `test_retention_activity`           |
| Owners and Admins filter by action, actor, target, time and cursor and export their own events as CSV.                                                                               | A21, A51, A60, B70–B75                      | `test_activity_query`, `test_filtered_grants_and_csv`, `test_signed_access_by_role`                                 |

Activity for sign-in settings, billing, data exports and the staff console must
be checked alongside those operations when their respective pieces add them.

## Entitlements and activation

| Rule                                                                                                                                                                                                            | Checks                                                    | Representative test                                                                         |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| Read seats, storage, builds, scans, places, SSO and activity from one service. Preserve today's defaults. Apply build budgets to both person and organization. Team creation and sign-ups have separate limits. | A87–A90, A104, B16–B17, B37, B111–B115, C23–C31, C71, C77 | `test_plan_fields`, `test_budget_lock`, `test_team_limits`, `test_build_budget`             |
| The switch defaults off. Preserve legacy access and request costs. Check legacy rows before activation.                                                                                                         | A103, A119–A120, C13–C15, C78                             | `test_switch_keeps_legacy_surface`, `test_request_costs`, `test_sync_preflight`             |
| Keep the signed and visitor request paths separate and check the active place and scan before repair and publication.                                                                                           | A123–A151                                                 | `test_customer_submission`, `test_photo_repair_requires_active_owner`, `test_request_erase` |

## Independent checks

Some rules are deliberately enforced twice. A3 checks the organization policy
when reading an existing link session, after the open-time check A114. A6 checks
the tenant named by a share against the current place owner after selecting that
place. B45 checks the Owner again during cancellation after the route check.
B124 covers the camera scope selected before key issuance checks link policy.
These cases use changed state or independently constructed rows to test each
check separately.

## Running the checks

From `apps/api`, use an isolated disposable PostgreSQL database with PostGIS.
Set `TEST_DATABASE_URL` and `DATABASE_URL` to that database and `PIECE` to a
private scratch directory. Use
`uv run python tests/check_account_rules.py --list` to read the mappings.
Run `heavy uv run python tests/check_account_rules.py A0 B11 C2` for a subset,
or omit IDs to check all rules. Give each parallel process a separate database.

Each batch first runs every distinct named test on an unchanged copy. A failed,
skipped or missing baseline case stops the batch before any rule is removed.
Each case changes one rule on a private copy, imports that copy in a fresh
process, and runs the relevant API files with the named test first. A collection
or setup error does not count. The named test must fail during its call.
`test_rule_inventory` checks the test names and compiles every substitution.

## Draw and photo positions

Draw remains limited to founder places with Draw enabled. The HTTP matrix
contains both service reads as `deny` for every customer role. The table
below includes the background operations that have no HTTP method.
D0–D25 cover the correction command and workers. D26–D63 cover access,
visibility, retention and activity. D64–D68 check moved scans, deleted
sources and one organization per command. D69 hides a picture whose only
deleted source is a hidden or skipped camera. Each inventory entry specifies
the test and the exact substitution.

| Operation                                                               | Authorized caller and scope                                                                                          | Visibility and tests                                                                                                                                                                                                                                                      |
| ----------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| GET Draw snapshot                                                       | Live room service for the current founder place                                                                      | Check the organization in the reader transaction. Use visible elements, the same capture, shown job and quick or final surface. Keep the customer snapshot raw. `test_live_draw`, `test_snapshot_move`, `test_draw_bound_capture`, `test_room_projection_and_replacement` |
| GET Draw cleanup                                                        | Live room service in that place                                                                                      | Return pending recoveries only while their sources are visible. `test_draw_visibility`, `test_live_draw`                                                                                                                                                                  |
| Draw request, automatic replacement, cancellation and score             | Founder place Editor or above, or operator                                                                           | Viewers can read visible jobs and status. Check retries and hidden or skipped cameras. `test_every_operation_by_role_and_place`, `test_draw_evidence`, `test_draw_outcome`                                                                                                |
| Draw claim, warm capture, progress, operation, finish, fail and cleanup | Live room service, scene and job lease                                                                               | Check sources and suspension before authorizing and publishing. Record lifecycle events without camera data. `test_draw_lifecycle`, `test_draw_sources`, `test_suspension_after_claim`, `test_durable_deletion_before_and_after_id`                                       |
| Manual camera release and automatic movement                            | A place Editor can release a manual placement. The service can report movement for the matching calibration version. | A deleted scan has no visible sensor. `test_camera_retry`, `test_owner_pairs_and_places_while_pc_stays_signed_out`                                                                                                                                                        |
| Mesh and full-resolution publication                                    | Build worker for the scan’s capture and phone                                                                        | Scope the `photo_poses` rows by job and capture. Keep the underlying photo and its raw pose. `test_published_job`, `test_publish_sidecar`, `test_fullres_binding`                                                                                                         |
| `app.scripts.photo_poses` preview, apply and undo                       | Staff command for a whole mesh job in one active organization                                                        | Check before storage, compare after reading, lock for writes. Audit applied changes. `test_correction_storage`, `test_correction_binding`, `test_correction_write_lock`, `test_correction_events`, `test_one_command_one_tenant`, `test_command_holds_selection`          |
| Final deletion                                                          | Retention worker for the scan and its previous places                                                                | Capture and job deletion cascade to poses. Match Draw references in the corresponding place. `test_pose_cascade`, `test_draw_purge`                                                                                                                                       |
| Request video check                                                     | Operator using the existing request list and private video link                                                      | Only the marked test requests are selected. `scripts/tests/test_request_video_check.py`, `test_customer_submission`, `test_request_access_stops`                                                                                                                          |

## Departures, recovery and compatibility

| Rule                                                                                                                                                                                                                                            | Checks                 | Representative test                                                                                                                                                |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| A suspended principal may request deletion but cannot leave their own home. Restoration retains suspension and restores only places deleted together. The last founder Owner must transfer first.                                               | E0–E7, E67             | `test_suspended_home`, `test_personal_cancel`, `test_preserve_suspended_home`, `test_staff_suspended_home`, `test_cancel_boundary`, `test_founder_transfer_first`  |
| An active team has an Owner. Only involuntary loss or departure during suspension can leave it awaiting staff. Leaving, deleting, retiring a membership and the nightly sweep all schedule a team with no live member for seven-day deletion.   | C39, C41, E8–E19       | `test_owner_invariant`, `test_empty_team`, `test_only_member`                                                                                                      |
| Staff deletion requires a reason. A shared home becomes a team. Record conversion, recovery, restoration and erasure. Return previous Owners as Viewers and retain other roles.                                                                 | E19–E28                | `test_staff_shared_home`, `test_personal_cancel`, `test_purge_clock`, `test_closing_team_cancel`, `test_restored_membership`                                       |
| End keys and invitations on deletion and involuntary removal. Checks of active issuers at use are a second check after revocation.                                                                                                              | B32–B33, E29–E32       | `test_issued_grants`, `test_live_key_issuer`                                                                                                                       |
| Serialize deletion with creation, joining, crossed departures and cancellation. Include closing teams when locking and recheck membership.                                                                                                      | B98, C38, C97, E33–E37 | `test_crossed_homes`, `test_locked_exit`                                                                                                                           |
| Require one choice per team. A handover must name another live member with an address. Notify after commit and keep a pending notice until delivery succeeds. Retry only for a current Owner.                                                   | C45–C48, E38–E50       | `test_named_owner`, `test_notice`, `test_notice_generation`                                                                                                        |
| Bind legacy keys only to an active Owner. Preserve switch-off keys and erasure timing. Reconcile replacement registrations in one pass. Require verified address information for configured founder changes. Keep claimed guest viewing access. | E51–E63                | `test_bind_owner`, `test_sync_report`, `test_binding_only_sync`, `test_legacy_return`, `test_addressless_refresh`, `test_config_to_explicit`, `test_service_claim` |
| Replace an invitation secret on resend. Use a fresh draw from the system random generator for each invitation and view link. C18 and C20 check encoded length.                                                                                  | E64–E66                | `test_invites`, `test_random_source`                                                                                                                               |
| Reconciliation revokes an erased issuer’s keys in both switch states.                                                                                                                                                                           | J01                    | `test_reconcile_erased_issuer`                                                                                                                                     |
| The scheduled retention pass retries outstanding Owner notices when organizations are enabled.                                                                                                                                                  | J02                    | `test_owner_mail_sweep`                                                                                                                                            |
| Activity resolves people, invitation and share labels only in the selected organization at read time.                                                                                                                                           | J03–J05                | `test_activity_labels`                                                                                                                                             |
| Tell the signed-in person which sign-in method the selected organization requires before opening a place.                                                                                                                                       | J06                    | `test_policy_recovery`                                                                                                                                             |
| Activity labels stay readable during suspension. Recheck the role on every batch.                                                                                                                                                               | J07–J08                | `test_activity_rechecks_role`                                                                                                                                      |

## Joined web screens

From `apps/api`, run `python tests/check_join_web.py` with `PIECE` set to a
private scratch directory. The [inventory](../apps/api/tests/join_web_rules.jsonl)
gives each test file and the source change to try on a copy. Each check requires
a clean baseline and a failure in the named test.

| Rule                                                         | Check | Test beginning                |
| ------------------------------------------------------------ | ----- | ----------------------------- |
| Enable the adapters only for organizations.                  | U01   | `isolates the`                |
| Enable Security only for hosted sign-in.                     | U02   | `isolates the`                |
| Enable Plan only for configured billing modes.               | U03   | `isolates the`                |
| Require organizations for the hosted session.                | U04   | `isolates the`                |
| Require the hosted sign-in switch for that session.          | U05   | `isolates the`                |
| Hide company providers without SSO.                          | U06   | `requires configured HTTPS`   |
| Allow only HTTPS company origins.                            | U07   | `requires configured HTTPS`   |
| Require an exact company origin without credentials.         | U08   | `requires configured HTTPS`   |
| Restrict company provider identifiers to safe characters.    | U09   | `requires configured HTTPS`   |
| Refuse a refreshed session for a different person.           | U10   | `holds the hosted bearer`     |
| Hold a new session until age is confirmed.                   | U11   | `holds the hosted bearer`     |
| Keep read-only teams out of write controls.                  | U12   | `keeps plan recovery`         |
| Match the exact trusted origin for each billing action.      | U13   | `pins plan requests`          |
| Require nonnegative integer usage counts.                    | U14   | `pins plan requests`          |
| Reject deletion without a personal organization.             | U15   | `does not accept incomplete`  |
| Send deletion to the personal organization.                  | U16   | `sends deletion decisions`    |
| Require a nonempty set of ownership decisions.               | U17   | `does not accept incomplete`  |
| Require valid successor records.                             | U18   | `does not accept incomplete`  |
| Require a valid erasure date before accepting deletion.      | U19   | `does not accept incomplete`  |
| Reset stale successor choices on membership changes.         | U20   | `does not submit an inferred` |
| Offer fresh proof on an expired deletion request.            | U21   | `offers fresh sign-in`        |
| Keep email changes out of required sign-in recovery.         | U22   | `limits recovery to`          |
| Offer enrollment only for a two-step requirement.            | U23   | `limits recovery to`          |
| Reject excess decimal places for the invoice currency.       | U24   | `converts only exact amounts` |
| Require a positive adjustment.                               | U25   | `converts only exact amounts` |
| Limit adjustments to the remaining balance.                  | U26   | `converts only exact amounts` |
| Respect the API adjustment limit.                            | U27   | `converts only exact amounts` |
| Reject unsupported precision.                                | U28   | `converts only exact amounts` |
| Accept plain decimal input only.                             | U29   | `converts only exact amounts` |
| Keep social redirects out of fresh proof.                    | U30   | `keeps fresh proof`           |
| Keep registration out of fresh proof.                        | U31   | `keeps fresh proof`           |
| Hide token login on the organization sign-in screen.         | U32   | `keeps disabled providers`    |
| Offer only configured social methods.                        | U33   | `opens only the configured`   |
| Drop pending team confirmations on renewal.                  | U34   | `dismisses a pending team`    |
| Keep legacy place menus and requests with organizations off. | U35   | `keeps legacy place menus`    |
| Withhold trash during suspension.                            | U36   | `only shows trash for owned`  |
| Withhold trash during billing read-only access.              | U37   | `only shows trash for owned`  |
| Keep trash restricted to Owners, Admins and Editors.         | U38   | `only shows trash for owned`  |
| Editing a shared place does not authorize deleting it.       | U39   | `only shows trash for owned`  |

## Personal data rights

The [section 3 and 4 rule list](DATA_RIGHTS_RULES.md) covers consent,
support, exports and deletion, with the [same removal procedure](../apps/api/tests/check_account_rules.py)
and the [rights inventory](../apps/api/tests/data_rights_rules.jsonl).
Run with `--rights`. The additional provider transport checks run separately
from `tools/agent-cloud` using `uv run python tests/check_provider_rules.py`.

## Continuity, providers and erasure

| Rule                                                                                                                                                                   | Checks    | Tests                                                                                                   |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------- | ------------------------------------------------------------------------------------------------------- |
| Isolate each failing cleanup, log its ID and count the deferred work. Retry with the rows intact.                                                                      | R311–R315 | `test_independent_erasure`, `test_account_retry`, `test_raw_derivatives`, `test_rounds_are_independent` |
| Revoke Apple access when possible. Retry provider outages with backoff. After seven days, or immediately without a stored token, delete the link and note the outcome. | R316–R321 | `test_managed_erase[missing]`, `test_managed_erase[outage]`                                             |
| Erase team uploads, sites and access history when explicitly deleted or left empty. Verify storage before issuing a receipt.                                           | R322–R325 | `test_team_files[admin]`, `test_team_files[last]`                                                       |
| Bind OpenAI to its own choice at the start of a hosted run. Require its original version, live authorized person, active organization and place.                       | R326–R334 | `test_second_stage`, `test_bind_finishing_stage`                                                        |
| Require a compatible runner, return the current decision on each heartbeat and check it again for OpenAI reservations.                                                 | R335–R338 | `test_provider_protocol`                                                                                |
| Commit the export lease before streaming, allow repeated requests, recover after worker death and protect a live writer beyond the lease.                              | R339–R343 | `test_export_lease`, `test_killed_export`, `test_busy_writer_skipped`, `test_lease_overrun`             |
| Allow reading Privacy, withdrawal, export, download and account deletion when terms change or the account is suspended. Other changes stay restricted.                 | R344–R350 | `test_access[terms]`, `test_access[suspended]`                                                          |
| Omit targets and exact times of activity about hidden places and scans. Count omitted shared models and explain why.                                                   | R351–R354 | `test_hidden_events`                                                                                    |
| When a member leaves, retain other organizations’ requests and videos and clear the member’s contact details. Treat deletion counts as lower bounds across retries.    | R355–R357 | `test_team_request`, `test_account_retry`                                                               |
| Apply only the selected age limit. Filter candidates in SQL and ignore aborted attempts. Keep active jobs and incomplete files.                                        | R358–R359 | `test_filter_before_lock`, `test_raw_derivatives`                                                       |
| Expire extracted images and worker copies with the source. Keep published models and expose recording expiry to readers and rebuilds.                                  | R360–R365 | `test_raw_derivatives`                                                                                  |
| Respect deletion notice order, back off after delivery errors, continue with other recipients and set a notice aside after eight failures.                             | R366–R368 | `test_retry_mail`                                                                                       |
| Use the verified address to delete matching hosted verification records where present. Preserve other addresses.                                                       | R369–R370 | `test_managed_erase[success]`                                                                           |
| Describe retained activity before erasure. Immediately detach actor, address, browser and personal target while preserving action and time.                            | R371–R375 | `test_redaction`, `test_redaction_upgrade`                                                              |
| Both activity periods are optional. Only the retention role applies configured event and address deadlines while rights are on.                                        | R376–R379 | `test_audit_limits`                                                                                     |
| After rollback, let only verified pending customers see or cancel their own tickets and continue processing them.                                                      | R380–R382 | `test_rollback_pending`                                                                                 |
| Wait for provider deletion confirmation. The live worker can recover and settle a pending operation after the room closes.                                             | R383–R384 | `test_deferred_draw`, `test_provider_settlement`                                                        |
| Bind a staff deletion ticket to the verified sign-in subject, using the same deadline and notice as personal deletion.                                                 | R385–R386 | `test_staff_ticket`                                                                                     |
| Limit support visits to 50 per page and continue from the last ID in this organization.                                                                                | R387–R389 | `test_support_pages`                                                                                    |
| Resolve last ownership from Privacy through the same handover or deletion decisions as the account endpoint.                                                           | R390–R391 | `test_privacy_succession`                                                                               |
| Keep the finishing grant bound to its precise run, account, place, document and live person.                                                                           | R392–R397 | `test_second_stage`                                                                                     |
| Remove support visit records on team erasure. Complete private multipart cleanup for tickets that predate rollback.                                                    | R398–R399 | `test_team_files[admin]`, `test_rollback_pending`                                                       |
| Omit inaccessible place and scan references even after the recovery period and receipt lifetime.                                                                       | R400–R401 | `test_hidden_after_purge[place.deleted]`, `test_hidden_after_purge[scan.deleted]`                       |
| While disabled, keep only the two pending ticket operations reachable.                                                                                                 | R402      | `test_rollback_no_ticket`                                                                               |
| Wait for storage before purging a team. Leave the place and its recording references available for retry.                                                              | R403      | `test_team_waits_for_storage`                                                                           |
| Skip busy exports. Recheck the writer and the committed lease before clearing any files.                                                                               | R404–R406 | `test_busy_writer_skipped`, `test_writer_rechecks_lease[busy]`, `test_writer_rechecks_lease[replaced]`  |

### Provider transport and inventory

Run `uv run python tests/check_provider_rules.py` in `tools/agent-cloud` with
a scratch directory in `PIECE`. The [runner checks](../tools/agent-cloud/tests/check_provider_rules.py)
remove one condition per copy and use mock transports. The
[source index](DATA_RECIPIENTS.md) maps hosts and SDK clients to files and
purposes. `test_outside_companies` compares it with source in apps and tools
and checks that adding a new host or SDK client changes the result.

| Rule                                                              | Checks | Tests                                             |
| ----------------------------------------------------------------- | ------ | ------------------------------------------------- |
| Negotiate provider checks at claim.                               | P1, P2 | `test_openai_choice[False]`                       |
| An absent heartbeat decision is a refusal.                        | P3     | `test_openai_choice[None]`                        |
| Check before sending any finishing input, including the estimate. | P4     | `test_openai_choice[False]`                       |
| Recheck before retrying an estimate or reserving the charge.      | P5, P6 | `test_withdraw_at_preflight`                      |
| Recheck after reservation before sending a paid request.          | P7     | `test_withdraw_after_reservation`                 |
| Preserve the existing run when data rights are off.               | P8     | `test_count_reserve_stream_settle_then_responses` |

See [operations rules](OPERATIONS_RULES.md) for section 9.

## Joined service checks

Run `tests/check_account_rules.py` with these IDs from the API directory.

| ID  | Rule                                                                  | Test                                        |
| --- | --------------------------------------------------------------------- | ------------------------------------------- |
| J09 | Publish an archive only while the personal home still matches.        | `join_rights::test_directory_during_export` |
| J10 | Refresh the person before publication to honor a concurrent deletion. | `join_rights::test_delete_during_export`    |
| J11 | Include the requester’s staff role in their own archive.              | `join_rights::test_personal_archive`        |
| J12 | Export the plan and status without provider identifiers.              | `join_rights::test_personal_archive`        |
| J13 | Include hosted sign-in status in the personal archive.                | `join_rights::test_personal_archive`        |
| J14 | Permit export and refuse new consent during read-only billing.        | `join_rights::test_read_only_export[False]` |
| J15 | Use the same last Owner decisions in Privacy and Account.             | `join_deletion::test_paid_exit`             |
| J16 | Erase the linked hosted sign-in when the hold ends.                   | `join_deletion::test_hosted_purge`          |

| Rule                                                   | ID  | Test                                                   |
| ------------------------------------------------------ | --- | ------------------------------------------------------ |
| Require a current session to cancel a hosted deletion. | J17 | `join_deletion::test_pending_requires_current_session` |

| Rule                                                      | ID  | Test                                                                                  |
| --------------------------------------------------------- | --- | ------------------------------------------------------------------------------------- |
| Require guest permission before recording.                | U40 | `does not start a recording or contact a provider before consent`                     |
| Ask for each processor separately.                        | U41 | `asks each provider independently and posts only affirmative decisions`               |
| Retry completion on the original recording.               | U42 | `retries completion on the original recording after a storage outage`                 |
| Bind each Privacy change to its organization.             | U43 | `binds independent decisions to the current sign-in and organization after new terms` |
| Skip recording prompts and requests while rights are off. | U44 | `keeps the release recording request unchanged when rights are off`                   |
| Ask again when the displayed version changes.             | U45 | `asks again after a change to the recording version`                                  |

## Legal pages (section 8)

[Removal inventory](legal/rules.jsonl) and [scratch runner](legal/mutate.mjs).
The named checks are in [legal.test.mjs](../apps/web/scripts/legal.test.mjs).
Run `node docs/legal/mutate.mjs` with PIECE set. It writes legal-removals.tsv
and checks the original tests before changing one rule at a time.

| Rule                                                                                                                              | Checks  | Representative test    |
| --------------------------------------------------------------------------------------------------------------------------------- | ------- | ---------------------- |
| LEGAL_LIVE defaults off and accepts only true. Exclude the globe and embedded sites.                                              | L0–L2   | off and other sites    |
| Require a release version that is not marked Draft.                                                                               | L3–L4   | live requires approval |
| Every field must contain text without blanks or injected lines.                                                                   | L5–L7   | each blank             |
| Require a security email, a calendar date and a future expiry.                                                                    | L8–L11  | only a valid contact   |
| Publish only the exact reviewed output.                                                                                           | L12     | approval covers        |
| Treat approved values as text.                                                                                                    | L13     | app build replaces     |
| Show Draft, version and date until approval. Include the contact and expiry fields in security.txt.                               | L14–L18 | drafts are complete    |
| Terms links to /licences.txt. Every legal page works without scripts.                                                             | L19–L20 | drafts are complete    |
| Apply the gate to the app build. With it off keep the old pages and omit all new files.                                           | L21, L0 | app build replaces     |
| Include Privacy, Terms, Cookies, Subprocessors, Data Processing Addendum, Acceptable Use, Security and /.well-known/security.txt. | L22–L29 | drafts are complete    |

[Source tests](legal/sources.test.mjs) check the mapping of every paragraph,
sentence counts and the presence of the referenced files and symbols.

A127 keeps a visitor’s request and video during ordinary account cleanup. `test_join_off::test_keep_visitor_video` checks it. A separate data rights request covers the visitor’s records in `test_rights_deletion::test_erase`.

Preserve ownerless submissions when removing an old sign-in binding. J18 uses `test_join_off::test_keep_visitor_video`.

Read capture expiry in the list query. J19 uses `test_join_off::test_capture_reads`.

Include recording expiry when refreshing an archive under lock. J20 uses `test_join_off::test_capture_reads`.

Read expiry with a resumed bundle. J21 uses `test_join_off::test_capture_reads`.

Use the release active scene query with the new switches off. J22 uses `test_join_off::test_active_scenes_cost`.

Stop before changing the release schema if a reader holds the required tables. J23 uses `test_organization_migration::test_backup_pauses_before_changes`.

Build indexes on existing tables concurrently. J24 uses `test_organization_migration::test_online_upgrade_can_resume`.

Repair an incomplete concurrent build when retrying the upgrade. J25 uses `test_organization_migration::test_online_upgrade_can_resume`.

Never queue for the initial table locks. J26 uses `test_organization_migration::test_release_ddl`.

Set a short lock timeout before each schema step. J27 uses `test_organization_migration::test_release_ddl`.

Include later schema targets in the initial lock check. J28 uses `test_organization_migration::test_release_ddl`.

Defer the existing usage table check until after the column change. J29 uses `test_organization_migration::test_release_ddl`.

Backfill no more than 256 accounts per batch. J30 uses `test_organization_migration::test_release_ddl`.

Commit schema changes before checking existing rows. J31 uses `test_organization_migration::test_release_ddl`.

Release validation locks between tables. J32 uses `test_organization_migration::test_release_ddl`.

Reserve the account lock before installing sign-in. J33 uses `test_organization_migration::test_release_ddl`.

Reserve the recording locks before installing data rights. J34 uses `test_organization_migration::test_release_ddl`.

Reserve both existing tables before installing billing. J35 uses `test_organization_migration::test_release_ddl`.

Reserve the people lock before adding staff roles. J36 uses `test_organization_migration::test_release_ddl`.

Pause cleanly when a snapshot delays a concurrent index. J37 uses `test_organization_migration::test_index_reader_retry`.

Finish the documented return cleanup on the scheduled pass. J38 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Match the original personal account. J39 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Preserve a person who selected a different home. J40 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

A team receipt never retires a personal identity. J41 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Wait until the account sign-in binding is gone. J42 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Wait until the account address is cleared. J43 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Require the same receipt owner. J44 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Match the deleted subject. J45 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Require an account receipt. J46 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Match the exact deletion request. J47 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Preserve an identity with a new login. J48 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Keep identities with other memberships. J49 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Keep staff assignments. J50 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Leave scheduled erasures to their worker. J51 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Preserve linked sign-ins. J52 uses `test_return_cleanup::test_return_cleanup[scheduled]`.

Keep the history snapshot read only. J53 uses `test_history_cost::test_history_snapshot`.

Read the whole timeline from one PostgreSQL snapshot. J54 uses `test_history_cost::test_history_snapshot`.

Only the requested place can satisfy the history lookup. J55 uses `test_history_cost::test_history_reads[events]`.

Exclude deleted places from the history lookup. J56 uses `test_history_cost::test_history_reads[events]`.

Refuse a history lookup without a matching place. J57 uses `test_history_cost::test_history_reads[events]`.

Require a live place when listing events. J58 uses `test_history_cost::test_history_reads[events]`.

Require a live place when listing versions. J59 uses `test_history_cost::test_history_reads[versions]`.

Require a live place when grouping activity. J60 uses `test_history_cost::test_history_reads[activity]`.

Apply the place check when filtering versions. J61 uses `test_history_cost::test_history_reads[versions]`.

Apply the place check when filtering observations. J62 uses `test_history_cost::test_history_reads[events]`.

Check the active place together with its hidden sensors. J63 uses `test_history_cost::test_history_reads[activity]`.
