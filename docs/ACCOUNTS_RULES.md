# Account rules and their tests

The [contract](ACCOUNTS.md) defines the roles. The tables below cover section 1,
section 4 and the entitlements paragraph of section 5. The [inventory](../apps/api/tests/account_rules.jsonl)
pairs each rule with a source change and the exact pytest case that must fail.
A covers the individual permissions and events, B the independent checks at other
points in the request, and C the storage, plan and lifecycle checks. The
[route matrix](../apps/api/tests/organization_routes.txt) records the expected
minimum role and allowed shares, independently of the gate.

## People, organizations and places

| Rule                                                                                                                                                                                                                          | Checks                                                                                 | Representative test                                                                                                                      |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Accounts remain the tenant. Existing place owners and the columns of places, uploads, sites and land workspaces stay unchanged.                                                                                               | C0–C1                                                                                  | `test_tenant_upgrade`                                                                                                                    |
| People have unique principals, email, name, photo key, age fields, creation and deletion dates. Memberships have person, account, role and join time.                                                                         | C2–C5, C12                                                                             | `test_tenant_upgrade`, `test_identity_membership`                                                                                        |
| Each existing principal is backfilled as Owner. First sign-in creates a person and personal organization together, once.                                                                                                      | C4–C5, A24, A38, C80                                                                   | `test_first_login_serialized`, `test_signup_and_audit_are_atomic`                                                                        |
| Organizations have a name, personal or team kind, suspension fields, settings and plan.                                                                                                                                       | C6–C7, A62                                                                             | `test_tenant_upgrade`, `test_entitlements_and_suspension`                                                                                |
| A person can belong to several organizations. X-Organization selects one. Without it, use the last selection. Return 404 for nonmembers.                                                                                      | A23, A64–A65, B18–B19                                                                  | `test_identity_selection_and_deletion`                                                                                                   |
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
| Require recent authentication for team creation, deletion and transfers. A personal deletion requests explicit decisions about last ownership. A handover remains in effect after cancellation.                               | A83–A84, A117–A118, B46–B48, B76–B78, B94–B96, C32–C34, C38–C51, C97, C100             | `test_create_proof`, `test_choose_owner`, `test_deleted_team_cancel`, `test_cancel_boundary`                                             |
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
private scratch directory. Run the baseline tests first. Then use
`uv run python tests/check_account_rules.py --list` to read the mappings.
Run `heavy uv run python tests/check_account_rules.py A0 B11 C2` for a subset,
or omit IDs to check all rules. Give each parallel process a separate database.

Each case changes one rule on a private copy, imports that copy in a fresh
process, and runs the relevant API files with the named test first. A collection
or setup error does not count. The named test must fail during its call.
`test_rule_inventory` checks the test names and compiles every substitution.
