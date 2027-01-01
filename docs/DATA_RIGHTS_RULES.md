# Data rights rules and their tests

These checks cover [section 3 and the data rights events in section 4](ACCOUNTS.md).
[Account rules](ACCOUNTS_RULES.md) covers the shared permission matrix, membership
changes, team succession, append-only log and activity readers. Each ID in the
[rule inventory](../apps/api/tests/data_rights_rules.jsonl) names a single source
change and the exact pytest case required to detect it. The checks use synthetic
records and local substitutes for external services.

## Activation and consent

| Rule                                                                                                                                                                                              | Checks                                   | Tests                                                                                                                                                                     |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Keep rights off by default. Require both ORGANIZATIONS and DATA_EXPORT. Apply the minimum age of 18.                                                                                              | R0–R4, R139, R141                        | `test_switch`, `test_age_and_scope`, `test_switched_off`                                                                                                                  |
| Ask again when an earlier age confirmation was below 18.                                                                                                                                          | R19–R20                                  | `test_age_and_scope`                                                                                                                                                      |
| With LEGAL_LIVE, restrict access outside account recovery, privacy and exit until the person accepts exactly the outstanding, configured Terms and Privacy versions.                              | R6–R8, R96                               | `test_versions`, `test_unconfigured`                                                                                                                                      |
| Record the person or guest, document, version, surface, time and withdrawal. Only the current version counts. Keep a single active decision per person or guest and document for ongoing consent. | R9–R12, R97, R99, R209–R210              | `test_consent`, `test_unconfigured`, `test_conflicting_documents`, `test_models_match_migrations`                                                                         |
| Require recording consent on web and phone. Store the guest decision against the place. Keep the old client flow with the switch off.                                                             | R5, R13–R16, R134–R136, R143             | `test_consent`, `test_guest_and_phone`, `test_sensor_grant_needs_consent`, `test_installed_phone`, `test_switched_off`, `test_guest_refresh`, `test_recording_operations` |
| Check consent for scan creation, pairing, browser camera recording and each upload step through completion.                                                                                       | R144–R159                                | `test_guest_and_phone`, `test_installed_phone`, `test_recording_operations`                                                                                               |
| Apply current consent on installed devices, retries and resumed sessions.                                                                                                                         | R166–R169                                | `test_existing_devices`                                                                                                                                                   |
| Name Anthropic. Check the current choice, active actor, place permission and role before modeling or resuming work. Withdrawal disables processing.                                               | R68–R76, R98, R100–R104, R131–R133, R142 | `test_provider`, `test_provider_scope`, `test_pending_provider_is_inert`, `test_unconfigured`, `test_worker_consent`, `test_alert_permission`, `test_switched_off`        |
| Bind alert processing separately and check the person who changes the alert.                                                                                                                      | R105–R106, R170                          | `test_alert_permission`                                                                                                                                                   |
| Require the phone’s per-question Anthropic choice and control of that capture. Exclude wider property queries.                                                                                    | R200–R206                                | `test_phone_question`                                                                                                                                                     |
| Keep World Labs separate from Anthropic. Offer Atlas to the signed-in founder after consent. Recheck the original decision, place membership and role at claim and authorization.                 | R274–R293                                | `test_draw_choice`, `test_draw_worker`                                                                                                                                    |

## Deletion and restoration

| Rule                                                                                                                                                                                      | Checks                              | Tests                                                                                                                                                                                              |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Use the shared five-minute sign-in check on both routes. Allow deletion during suspension. Pending accounts can see their deadline and cancel.                                            | R29–R32, R211–R212                  | `test_freshness`, `test_delete_permission`, `test_handover_and_erasure`, `test_suspended_deletion`                                                                                                 |
| Show the personal deletion impact and deadline only when eligible. Recheck last ownership and personal home. A pending co-owner cannot keep a team active.                                | R35–R39, R174–R175, R266–R267       | `test_delete_permission`, `test_personal_only`, `test_last_owner`, `test_impact_and_lock`                                                                                                          |
| Check the seven-day deadline and both deletion timestamps. Restore only the affected places in the same home. Keep completed handovers in effect.                                         | R33–R34, R213–R217, R268            | `test_exact_deadline`, `test_delete_permission`, `test_changed_ticket[home]`, `test_changed_ticket[account]`, `test_changed_ticket[person]`, `test_handover_and_erasure`, `test_impact_and_lock`   |
| Queue requested, cancelled and completed notices to the verified address. Preserve delivery order and retry after relay failure.                                                          | R40–R43, R176                       | `test_delete_permission`, `test_erase`, `test_notices`, `test_notice_order`                                                                                                                        |
| Wait seven days and for active export writers. Finish existing tickets after rollback. Defer when storage is unavailable. Verify storage before recording completion.                     | R44–R45, R116–R120, R177, R296–R298 | `test_expired_or_unverified`, `test_incomplete_purge`, `test_place_storage`, `test_erase_waits_for_export`, `test_purge_state[person_id]`, `test_purge_state[person]`, `test_purge_state[account]` |
| Count sign-in rows, sessions and linked accounts. Revoke Apple authorization. Require an available eraser for the configured sign-in service.                                             | R46–R52, R130                       | `test_erase`, `test_neon_adapter`, `test_apple`                                                                                                                                                    |
| Match submissions by verified address or authenticated ownership. Preserve unrelated organization data. Remove personal files and visits. Count uploads, sites and places in the receipt. | R53–R57, R207–R208, R258–R260       | `test_expired_or_unverified`, `test_erase`                                                                                                                                                         |
| Refuse a recently erased identity on sign-in and during reconciliation until the temporary principal digest expires.                                                                      | R171–R173                           | `test_reconcile_stale`                                                                                                                                                                             |
| Recheck capture ownership and both photo-position parents before deleting storage. The foreign keys remove positions when the capture or job is erased.                                   | R235–R239                           | `test_recheck_before_erasure[capture]`, `test_recheck_before_erasure[job]`, `test_recheck_before_erasure[pose]`, `test_unlinked_pose_erasure`                                                      |
| Check the recording’s bundle owner and the storage roots before purging accounts, places or visits. Protect active and recent segments. Remove expired files and rows together.           | R299–R310                           | `test_raw_bundle`, `test_capture_path[bundle]`, `test_capture_path[account]`, `test_capture_path[place]`, `test_capture_path[scan]`                                                                |

## Personal archives

| Rule                                                                                                                                                                                | Checks                                         | Tests                                                                                                                                                                                        |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Include the person’s profile photo, consent history and activity as the human actor. Exclude other people and keys.                                                                 | R262–R265                                      | `test_archive_subject`                                                                                                                                                                       |
| Build private parts once per request. Check the person, personal organization, ownership, ready state and seven-day expiry on download. Bind videos to the requester and home.      | R77–R85, R124–R129, R137–R138, R178–R179, R188 | `test_export_rechecks_authority`, `test_export_requester_binding`, `test_export`, `test_export_scope`, `test_switched_off`, `test_routes`, `test_changed_home_cleanup`, `test_single_worker` |
| Bound part sizes and entry counts. Include a manifest and checksums. Clear abandoned and failed writes. Refuse unsafe paths.                                                        | R86–R88, R121–R123, R187                       | `test_large_file`, `test_export`, `test_killed_export`, `test_archive_paths`, `test_inconsistent_preview`                                                                                    |
| Use scan history, including earlier places. Exclude deleted places, scans, hidden evidence, ambiguous recordings and worker internals. Count omissions and list recovery deadlines. | R89–R95, R180–R186                             | `test_export`, `test_hidden_sources`, `test_inconsistent_preview`, `test_build_outputs`                                                                                                      |
| For Draw, recheck the current place and all source, hidden and skipped cameras. Include completed pictures and only the associated reference photos.                                | R218–R229                                      | `test_source_visibility`, `test_draw_and_poses`                                                                                                                                              |
| Match photo positions to the current owner, recording, build and visible frame publisher.                                                                                           | R230–R234                                      | `test_source_visibility`, `test_draw_and_poses`                                                                                                                                              |

## Retention, submissions and support

| Rule                                                                                                                                                                                                                | Checks                                  | Tests                                                                                                                            |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Only Owners set raw recording retention to 30, 90 or 365 days or until deletion. Default to no age limit. Keep active and incomplete uploads. Request expiry is separately opt-in.                                  | R22, R27, R58–R61, R111–R115, R197–R199 | `test_grants_and_policy`, `test_retention`, `test_raw_safety`, `test_filter_before_lock`                                         |
| Staff lookup, export and deletion require operator access and a reason. Match by email. Include received video and verify the entire private request prefix, including multipart uploads, before issuing a receipt. | R17–R18, R62–R67, R107–R110, R261       | `test_age_and_scope`, `test_records_closed_without_operator`, `test_staff_records`, `test_multipart_request`, `test_video_scope` |
| Only abort uploads within the requested directory. Treat incomplete listings, repeated uploads and storage errors as incomplete erasure.                                                                            | R269–R273                               | `test_upload_listing`                                                                                                            |
| Owners and Admins can grant support access for one or all current places for 24 or 72 hours. Scope visits and revocation to the organization.                                                                       | R21, R23–R26, R28, R140, R160–R165      | `test_grants_and_policy`, `test_switched_off`, `test_support_boundaries`                                                         |

## Activity

| Rule                                                                                                                                       | Checks               | Tests                                                                             |
| ------------------------------------------------------------------------------------------------------------------------------------------ | -------------------- | --------------------------------------------------------------------------------- |
| Record export requests, completion, download, failure and expiry.                                                                          | R189–R192, R250      | `test_export`, `test_lifecycle_activity`                                          |
| Record consent and withdrawal, support grants and revocation, and retention changes.                                                       | R193–R196, R249      | `test_conflicting_documents`, `test_grants_and_policy`, `test_lifecycle_activity` |
| Record staff request and report lookups, exports, deletions and purges, including searches without matches. Keep content out of the event. | R240–R248, R294–R295 | `test_staff_activity`                                                             |
| Record deletion, restoration, recording expiry and final erasure of the person and account.                                                | R251–R257            | `test_lifecycle_activity`                                                         |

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
| Respect deletion notice order, back off after delivery errors, continue with other recipients and set a notice aside after eight permanent address refusals.           | R366–R368 | `test_retry_mail`                                                                                       |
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

## Coverage and reproduction

`test_routes` asserts 505 operations. The 497 core operations use the account
matrix. `test_privacy_gate` covers the seven additional operations across five
roles and four combinations of ownership and sharing. It checks the public capabilities response separately.

`test_inventory` adds an unknown table, an object and an unfinished upload in
turn and requires each to fail the [inventory](DATA_INVENTORY.md) check.
`test_source_roots` also checks literal prefix names. `test_erase` uses the same
catalog and storage walk after erasure. It keeps audit and receipt identifiers
as documented. `test_draw_purge` in `test_rights_evidence.py` checks that another
organization's picture and camera position remain.

`test_empty_delete_cancel_race` runs two database transactions against one
request. `test_large_file` compares traced allocations while streaming 8 MiB
and 128 MiB files. `test_killed_export` terminates an export process during
upload and verifies recovery from incomplete parts.

From `apps/api`, run `uv run python tests/check_account_rules.py --rights --list`
to see the exact mapping. Use the [account rule procedure](ACCOUNTS_RULES.md)
with `--rights` before any IDs and an isolated database per worker.
Each batch requires a passing baseline. A collection error, a setup failure,
a skip or a failure in another test does not count as detecting a removal.
`test_rights_rules` checks the document, paths, case names and substitutions.

Require OpenAI review permission on the home runner. R407 uses `test_home_choices`.

Require the current OpenAI version from the person who enabled modeling. R408 uses `test_home_choices`.

Remember a team deletion requested with rights enabled. R409 uses `test_pending_team`.

Clear that request when restoring a team. R410 uses `test_restore_team`.

Keep the previous behavior for a new deletion when rights are off. R411 uses `test_restore_team`.

Keep team recording references until storage returns even during rollback. R412 uses `test_pending_team`.

Finish the requested team sweep even during rollback. R413 uses `test_pending_team`.

Do not cache the public recording and provider versions. R414 uses `test_recording_choice::test_public_choice`.

Bind a recording or processor agreement to the version displayed. R415 uses `test_recording_choice::test_displayed`.

Publish the current recording version. R416 uses `test_recording_choice::test_public_choice`.

Count only permanent refusals of this address. R417 uses `test_join_recovery::test_wait_for_relay`.

Keep queued notices during a mail outage. R418 uses `test_join_recovery::test_wait_for_relay`.

Wait before retrying an unavailable mail service. R419 uses `test_join_recovery::test_wait_for_relay`.

Require the original verified subject when finishing a pre-move request. R420 uses `test_join_recovery::test_legacy_before_move`.

Keep pending Draw cleanup discoverable after place deletion. R421 uses `test_rights_recovery::test_provider_settlement`.

Keep the release response for a missing recovery route. R422 uses `test_join_off::test_rollback_absence`.

Only the original installation can import a phone recording. R423 uses `test_phone_import::test_import`.

Require an explicit choice of the selected organization. R424 uses `test_phone_import::test_import`.

Require affirmative confirmation of a phone import. R425 uses `test_phone_import::test_import`.

Do not accept an integer as import confirmation. R426 uses `test_phone_import::test_import`.

Only Editors or higher may import. R427 uses `test_phone_import::test_import`.

Require current recording agreement for an import. R428 uses `test_phone_import::test_import`.

Only move a recording from the shared phone account. R429 uses `test_phone_import::test_source`.

Leave registered sites in place. R430 uses `test_phone_import::test_source`.

Leave expired recordings in place. R431 uses `test_phone_import::test_source`.

Require a recording receipt from the original registration. R432 uses `test_phone_import::test_source`.

Only move phone recordings. R433 uses `test_phone_import::test_source`.

Import only supported phone archives. R434 uses `test_phone_import::test_source`.

Leave proposed site captures in place. R435 uses `test_phone_import::test_source`.

Leave live recording references in place. R436 uses `test_phone_import::test_source`.

Leave attached recordings with their scan. R437 uses `test_phone_import::test_source`.

Every segment must come from that installation. R438 uses `test_phone_import::test_source`.

Record the import once for the chosen organization. R439 uses `test_phone_import::test_import`.

Serialize ownership changes on the recording. R440 uses `test_phone_import::test_locked`.

A later history binding does not authorize import. R441 uses `test_phone_import::test_late_binding`.

Keep a registration receipt for the phone recording. R442 uses `test_phone_import::test_import`.

Keep phone import absent without data rights. R443 uses `test_phone_import::test_import`.

Return control to the chosen account. R444 uses `test_phone_import::test_import`.

Require the original registration to include an installation. R445 uses `test_phone_import::test_late_binding`.

Serialize a transfer with phone registration. R446 uses `test_phone_import::test_locked`.

Count the import against the scan budget. R447 uses `test_phone_import::test_locked`.

Count existing uploads against storage before accepting a transfer. R448 uses `test_phone_import::test_import_storage`.

Remove shared phone control from the imported recording. R449 uses `test_phone_import::test_import_storage`.

Keep a cleanup ticket open while no storage is configured. R450 uses `test_billing_retirement::test_storage_retries`.

Run live cleanup rounds only with storage configured. R451 uses `test_rights_recovery::test_rounds_are_independent`.

Check that a cleanup round left nothing behind. R452 uses `test_rights_recovery::test_rounds_are_independent`.
