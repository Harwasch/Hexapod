# Account rules and their tests

## iPhone

The [inventory](../apps/ios/ci_scripts/account_rules.jsonl) records each independent
removal. Run [check_account_rules.py](../apps/ios/ci_scripts/check_account_rules.py)
from the repository root under the batch limit with Swift on PATH and PIECE set to
a scratch directory. It requires clean baselines, then changes a copy, checks the
named regression and restores the source before the next change. Compiler errors
do not count. Python checks cover resource and view wiring only. Device behaviour
requires the simulator and a signed build.

| Rule                                                                              | Checks | Representative test                                        |
| --------------------------------------------------------------------------------- | ------ | ---------------------------------------------------------- |
| Absent routes keep account, privacy and billing screens off.                      | I1     | `missingRoutesAreOffButOutagesAreNot`                      |
| An outage never means consent is off.                                             | I2     | `missingRoutesAreOffButOutagesAreNot`                      |
| Personal recovery requests omit the selected organization.                        | I3     | `missingRoutesAreOffButOutagesAreNot`                      |
| Other requests send X-Organization.                                               | I4     | `missingRoutesAreOffButOutagesAreNot`                      |
| Only Owners and Admins manage members and see billing.                            | I5     | `rolesAndSuspension`                                       |
| Viewers cannot scan.                                                              | I6     | `rolesAndSuspension`                                       |
| Suspension blocks scans.                                                          | I7     | `rolesAndSuspension`                                       |
| Suspension blocks invitations.                                                    | I8     | `rolesAndSuspension`                                       |
| Admins cannot invite Owners.                                                      | I9     | `rolesAndSuspension`                                       |
| Invite checks the current team.                                                   | I10    | `invitesAreScoped`                                         |
| Invite checks the role before sending.                                            | I11    | `invitesAreScoped`                                         |
| A recording or named provider choice sends its own type, value and phone surface. | I12    | `agreementAndChoices`                                      |
| The server stores phone consent.                                                  | I13    | `agreementAndChoices`                                      |
| Agreement names the exact pending versions.                                       | I14    | `agreementAndChoices`                                      |
| Terms open only at the configured site path.                                      | I15    | `agreementAndChoices`                                      |
| Every last-owned team needs a decision.                                           | I16    | `ownerMustChooseEachTeam`                                  |
| Only a listed member can receive ownership.                                       | I17    | `ownerMustChooseEachTeam`                                  |
| The server can direct deletion to the web account.                                | I18    | `deleteErrorsNeverAssumeSuccess`                           |
| Fresh sign-in failures require another login.                                     | I19    | `deleteErrorsNeverAssumeSuccess`                           |
| An ownership conflict returns choices before sign-out.                            | I20    | `deleteErrorsNeverAssumeSuccess`                           |
| Use in-app deletion with either privacy switch setting.                           | I21    | `deleteErrorsNeverAssumeSuccess`                           |
| Allow download only for a ready export.                                           | I22    | `exportIsPrivateAndBoundToPublishedParts`                  |
| Only download a part in the personal manifest.                                    | I23    | `exportIsPrivateAndBoundToPublishedParts`                  |
| An email challenge admits no session before a second factor.                      | I24    | `challengeHoldsCredentialsUntilFactorAndAge`               |
| Backup codes use their dedicated endpoint.                                        | I25    | `challengeHoldsCredentialsUntilFactorAndAge`               |
| Wait for the server age check before admission.                                   | I26    | `challengeHoldsCredentialsUntilFactorAndAge`               |
| Recheck pending terms after confirmation when age blocked the initial read.       | I27    | `agePrecedesRestrictedPendingRoute`                        |
| Refused privacy reads never admit an age-confirmed user.                          | I28    | `ageDenialIsNotASwitch`                                    |
| Without hosted auth, send and revoke through the original service.                | I29    | `offUsesOriginalServiceAndSession`                         |
| Retry revocation after an offline sign-out using the same issuer.                 | I30    | `signOutOfflineRevokesOriginalSessionOnNextWake`           |
| Sign-out wins over delayed profile responses.                                     | I31    | `signOutWinsPendingProfile`                                |
| Bind security sessions to the person.                                             | I32    | `securityBindsBothIds`                                     |
| Bind security sessions to the organization.                                       | I33    | `securityBindsBothIds`                                     |
| Reject the wrong selected organization.                                           | I34    | `wrongSelectionCannotChangeAccount`                        |
| Reject a different person in profile refresh.                                     | I35    | `wrongSelectionCannotChangeAccount`                        |
| Pending deletion admits only cancellation.                                        | I36    | `pendingDeletionCanOnlyCancel`                             |
| Changed documents block the account until agreement.                              | I37    | `updatedTermsBlockUntilConfirmed`                          |
| A blocked session releases no API credential.                                     | I38    | `pendingDeletionCanOnlyCancel`                             |
| Device consent never overrides server recording consent.                          | I39    | `serverConsentOverridesLocalChoice`                        |
| A lapsed user cannot record.                                                      | I40    | `serverConsentOverridesLocalChoice`                        |
| Legacy local consent applies when rights are off.                                 | I41    | `serverConsentOverridesLocalChoice`                        |
| Do not start cloud answers without the local person’s approval.                   | I42    | `providerCheckPrecedesTransmission`                        |
| Recheck current provider permission before transmission.                          | I43    | `providerCheckPrecedesTransmission`                        |
| An old provider task stops on account change.                                     | I44    | `providerCheckPrecedesTransmission`                        |
| Separate the queues of two people.                                                | I45    | `scopeAndRenewal`                                          |
| Separate the queues of two organizations.                                         | I46    | `scopeAndRenewal`                                          |
| Use renewed credentials only for the bound scope.                                 | I47    | `scopeAndRenewal`                                          |
| An upload belongs to its capture directory.                                       | I48    | `scopedCredentialsRejectOtherRoots`                        |
| Sign-out clears cached history and keeps pending recordings.                      | I49    | `signOutClearsCachesAndKeepsRecordings`                    |
| Deletion waits for a completion receipt.                                          | I50    | `cleanupOnlyAfterReceipt`                                  |
| Database unavailability receives its own state.                                   | I51    | `outageSurvivesRestart`                                    |
| Honor Retry-After seconds.                                                        | I52    | `outageSurvivesRestart`                                    |
| The deadline survives restart.                                                    | I53    | `outageSurvivesRestart`                                    |
| Manual retries also respect the deadline.                                         | I54    | `outageSurvivesRestart`                                    |
| Delegate callbacks wait out the same deadline.                                    | I55    | `outageSurvivesRestart`                                    |
| Unknown 503s use capped transient backoff.                                        | I56    | `unknownOutageRemainsRetryable`                            |
| Lost completion responses leave local bytes pending until reconciliation.         | I57    | `lostCompletionReconcilesOnRestart`                        |
| Only Testing shows the token editor and submit arrow.                             | I58    | `test_credentials_and_provider_entry_points`               |
| Use the provider gate at the live call site.                                      | I59    | `test_credentials_and_provider_entry_points`               |
| Keychain credentials stay on this phone.                                          | I60    | `test_credentials_and_provider_entry_points`               |
| Do not cache sign-in responses.                                                   | I61    | `test_credentials_and_provider_entry_points`               |
| Do not redirect sign-in requests.                                                 | I62    | `test_credentials_and_provider_entry_points`               |
| Hide Team for Editors and Viewers.                                                | I63    | `test_customer_controls`                                   |
| Only offer permitted invite roles.                                                | I64    | `test_customer_controls`                                   |
| Hide hosted security controls while off.                                          | I65    | `test_customer_controls`                                   |
| Expose privacy decisions only with rights.                                        | I66    | `test_customer_controls`                                   |
| Name each outside company.                                                        | I67    | `test_customer_controls`                                   |
| Show deletion scope and date before confirmation.                                 | I68    | `test_customer_controls`                                   |
| Collect per-team choices.                                                         | I69    | `test_customer_controls`                                   |
| Expose agreement and cancellation.                                                | I70    | `test_customer_controls`                                   |
| Handle migration in the new screen.                                               | I71    | `test_customer_controls`                                   |
| Plan has no prices or purchase actions.                                           | I72    | `test_customer_controls`                                   |
| Declare the required reasons found in app code.                                   | I73    | `test_reasons`                                             |
| Disclose linked data and no tracking.                                             | I74    | `test_data`                                                |
| Reject an upload after switching teams.                                           | I75    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Never substitute a different credential in an ongoing upload.                     | I76    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Recording uploads require consent.                                                | I77    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Provider work also needs the separate provider decision.                          | I78    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Each control request carries its selected organization.                           | I79    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Guest questions cannot reach outside processing when rights are enabled.          | I80    | `guestProviderIsOffWhenRightsAreEnabled`                   |
| Hide the gallery scan action for read-only members.                               | I81    | `test_role_and_credential_binding_at_entry_points`         |
| Disable camera starts for read-only members.                                      | I82    | `test_role_and_credential_binding_at_entry_points`         |
| Ask before starting a recording and always allow Stop.                            | I83    | `test_role_and_credential_binding_at_entry_points`         |
| Keep app storage in the current scope.                                            | I84    | `test_role_and_credential_binding_at_entry_points`         |
| Enable queue isolation on the app singleton.                                      | I85    | `test_role_and_credential_binding_at_entry_points`         |
| Long-running service clients stay in their originating scope.                     | I86    | `test_role_and_credential_binding_at_entry_points`         |
| Live segments use the original client.                                            | I87    | `test_role_and_credential_binding_at_entry_points`         |
| Drop the organization on off-site file redirects.                                 | I88    | `test_role_and_credential_binding_at_entry_points`         |
| Invoke cache cleanup on sign-out.                                                 | I89    | `test_role_and_credential_binding_at_entry_points`         |
| Discard the prior gallery on identity change.                                     | I90    | `test_role_and_credential_binding_at_entry_points`         |
| Forget history in every team of the signed-out person.                            | I91    | `signOutClearsOtherTeamsForThisPersonOnly`                 |
| Wait for a durable device identity before bundle registration.                    | I92    | `registrationWaitsForDurableDevice`                        |
| Expire downloaded views of stored scans on sign-out.                              | I93    | `signOutDropsDownloadedViewsOnlyAfterStorage`              |
| Check live registration with the same controls as queued uploads.                 | I94    | `liveControlSharesTheQueueDeadline`                        |
| Keep live completion outages across a restart.                                    | I95    | `liveControlSharesTheQueueDeadline`                        |
| Use a durable device for live controls.                                           | I96    | `test_role_and_credential_binding_at_entry_points`         |
| Bind live control requests to the recording account.                              | I97    | `test_role_and_credential_binding_at_entry_points`         |
| Bind an outgoing provider request to the checked bearer.                          | I98    | `providerRequiresSameCompanySessionAndBearer`              |
| A different company needs its own approval.                                       | I99    | `providerRequiresSameCompanySessionAndBearer`              |
| A sign-out during the consent check stops transmission.                           | I100   | `providerRequiresSameCompanySessionAndBearer`              |
