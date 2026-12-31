# Account rules and their tests

## iPhone

The [inventory](../apps/ios/ci_scripts/account_rules.jsonl) records each independent
removal. Run [check_account_rules.py](../apps/ios/ci_scripts/check_account_rules.py)
from the repository root under the batch limit with Swift on PATH and PIECE set to
a scratch directory. It requires clean baselines, then changes a copy, checks the
named regression and restores the source before the next change. Compiler errors
do not count. Python checks cover resource and view wiring only. Device behaviour
requires the simulator and a signed build.

| Rule                                                                                        | Checks | Representative test                                        |
| ------------------------------------------------------------------------------------------- | ------ | ---------------------------------------------------------- |
| Absent routes keep account, privacy and billing screens off.                                | I1     | `missingRoutesAreOffButOutagesAreNot`                      |
| An outage never means consent is off.                                                       | I2     | `missingRoutesAreOffButOutagesAreNot`                      |
| Personal recovery requests omit the selected organization.                                  | I3     | `missingRoutesAreOffButOutagesAreNot`                      |
| Other requests send X-Organization.                                                         | I4     | `missingRoutesAreOffButOutagesAreNot`                      |
| Only Owners and Admins manage members and see billing.                                      | I5     | `rolesAndSuspension`                                       |
| Viewers cannot scan.                                                                        | I6     | `rolesAndSuspension`                                       |
| Suspension blocks scans.                                                                    | I7     | `rolesAndSuspension`                                       |
| Suspension blocks invitations.                                                              | I8     | `rolesAndSuspension`                                       |
| Admins cannot invite Owners.                                                                | I9     | `rolesAndSuspension`                                       |
| Invite checks the current team.                                                             | I10    | `invitesAreScoped`                                         |
| Invite checks the role before sending.                                                      | I11    | `invitesAreScoped`                                         |
| A recording or named provider choice sends its own type, value and phone surface.           | I12    | `agreementAndChoices`                                      |
| The server stores phone consent.                                                            | I13    | `agreementAndChoices`                                      |
| Agreement names the exact pending versions.                                                 | I14    | `agreementAndChoices`                                      |
| Terms open only at the configured site path.                                                | I15    | `agreementAndChoices`                                      |
| Every last-owned team needs a decision.                                                     | I16    | `ownerMustChooseEachTeam`                                  |
| Only a listed member can receive ownership.                                                 | I17    | `ownerMustChooseEachTeam`                                  |
| The server can direct deletion to the web account.                                          | I18    | `deleteErrorsNeverAssumeSuccess`                           |
| Fresh sign-in failures require another login.                                               | I19    | `deleteErrorsNeverAssumeSuccess`                           |
| An ownership conflict returns choices before sign-out.                                      | I20    | `deleteErrorsNeverAssumeSuccess`                           |
| Use in-app deletion with either privacy switch setting.                                     | I21    | `deleteErrorsNeverAssumeSuccess`                           |
| Allow download only for a ready export.                                                     | I22    | `exportIsPrivateAndBoundToPublishedParts`                  |
| Only download a part in the personal manifest.                                              | I23    | `exportIsPrivateAndBoundToPublishedParts`                  |
| An email challenge admits no session before a second factor.                                | I24    | `challengeHoldsCredentialsUntilFactorAndAge`               |
| Backup codes use their dedicated endpoint.                                                  | I25    | `challengeHoldsCredentialsUntilFactorAndAge`               |
| Wait for the server age check before admission.                                             | I26    | `challengeHoldsCredentialsUntilFactorAndAge`               |
| Recheck pending terms after confirmation when age blocked the initial read.                 | I27    | `agePrecedesRestrictedPendingRoute`                        |
| Refused privacy reads never admit an age-confirmed user.                                    | I28    | `ageDenialIsNotASwitch`                                    |
| Without hosted auth, send and revoke through the original service.                          | I29    | `offUsesOriginalServiceAndSession`                         |
| Retry revocation after an offline sign-out using the same issuer.                           | I30    | `signOutOfflineRevokesOriginalSessionOnNextWake`           |
| Sign-out wins over delayed profile responses.                                               | I31    | `signOutWinsPendingProfile`                                |
| Bind security sessions to the person.                                                       | I32    | `securityBindsBothIds`                                     |
| Bind security sessions to the organization.                                                 | I33    | `securityBindsBothIds`                                     |
| Reject the wrong selected organization.                                                     | I34    | `wrongSelectionCannotChangeAccount`                        |
| Reject a different person in profile refresh.                                               | I35    | `wrongSelectionCannotChangeAccount`                        |
| Pending deletion admits only cancellation.                                                  | I36    | `pendingDeletionCanOnlyCancel`                             |
| Changed documents block the account until agreement.                                        | I37    | `updatedTermsBlockUntilConfirmed`                          |
| A blocked session releases no API credential.                                               | I38    | `pendingDeletionCanOnlyCancel`                             |
| Device consent never overrides server recording consent.                                    | I39    | `serverConsentOverridesLocalChoice`                        |
| A lapsed user cannot record.                                                                | I40    | `serverConsentOverridesLocalChoice`                        |
| Legacy local consent applies when rights are off.                                           | I41    | `serverConsentOverridesLocalChoice`                        |
| Do not start cloud answers without the local person’s approval.                             | I42    | `providerCheckPrecedesTransmission`                        |
| Recheck current provider permission before transmission.                                    | I43    | `providerCheckPrecedesTransmission`                        |
| An old provider task stops on account change.                                               | I44    | `providerCheckPrecedesTransmission`                        |
| Separate the queues of two people.                                                          | I45    | `scopeAndRenewal`                                          |
| Separate the queues of two organizations.                                                   | I46    | `scopeAndRenewal`                                          |
| Use renewed credentials only for the bound scope.                                           | I47    | `scopeAndRenewal`                                          |
| An upload belongs to its capture directory.                                                 | I48    | `scopedCredentialsRejectOtherRoots`                        |
| Sign-out clears cached history and keeps pending recordings.                                | I49    | `signOutClearsCachesAndKeepsRecordings`                    |
| Allow confirmed removal of a paused local recording.                                        | I50    | `cleanupOnlyAfterReceipt`                                  |
| Database unavailability receives its own state.                                             | I51    | `outageSurvivesRestart`                                    |
| Honor Retry-After seconds.                                                                  | I52    | `outageSurvivesRestart`                                    |
| The deadline survives restart.                                                              | I53    | `outageSurvivesRestart`                                    |
| The person may override an automatic delay.                                                 | I54    | `outageSurvivesRestart`                                    |
| Delegate callbacks wait out the same deadline.                                              | I55    | `outageSurvivesRestart`                                    |
| Cap server-requested pauses.                                                                | I56    | `shortAndCappedDeadlines`                                  |
| Lost completion responses leave local bytes pending until reconciliation.                   | I57    | `lostCompletionReconcilesOnRestart`                        |
| Only Testing shows the token editor and submit arrow.                                       | I58    | `test_credentials_and_provider_entry_points`               |
| Use the provider gate at the live call site.                                                | I59    | `test_credentials_and_provider_entry_points`               |
| Keychain credentials stay on this phone.                                                    | I60    | `test_credentials_and_provider_entry_points`               |
| Do not cache sign-in responses.                                                             | I61    | `test_credentials_and_provider_entry_points`               |
| Do not redirect sign-in requests.                                                           | I62    | `test_credentials_and_provider_entry_points`               |
| Hide Team for Editors and Viewers.                                                          | I63    | `test_customer_controls`                                   |
| Only offer permitted invite roles.                                                          | I64    | `test_customer_controls`                                   |
| Hide hosted security controls while off.                                                    | I65    | `test_customer_controls`                                   |
| Expose privacy decisions only with rights.                                                  | I66    | `test_customer_controls`                                   |
| Name each outside company.                                                                  | I67    | `test_customer_controls`                                   |
| Show deletion scope and date before confirmation.                                           | I68    | `test_customer_controls`                                   |
| Collect per-team choices.                                                                   | I69    | `test_customer_controls`                                   |
| Expose agreement and cancellation.                                                          | I70    | `test_customer_controls`                                   |
| Handle migration in the new screen.                                                         | I71    | `test_customer_controls`                                   |
| Plan has no prices or purchase actions.                                                     | I72    | `test_customer_controls`                                   |
| Declare the required reasons found in app code.                                             | I73    | `test_reasons`                                             |
| Disclose linked data and no tracking.                                                       | I74    | `test_data`                                                |
| Reject an upload after switching teams.                                                     | I75    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Never substitute a different credential in an ongoing upload.                               | I76    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Recording uploads require consent.                                                          | I77    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Provider work also needs the separate provider decision.                                    | I78    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Each control request carries its selected organization.                                     | I79    | `boundTransportChecksPersonTeamAndRecordingOnEveryAttempt` |
| Guest questions cannot reach outside processing when rights are enabled.                    | I80    | `guestProviderIsOffWhenRightsAreEnabled`                   |
| Hide the gallery scan action for read-only members.                                         | I81    | `test_role_and_credential_binding_at_entry_points`         |
| Disable camera starts for read-only members.                                                | I82    | `test_role_and_credential_binding_at_entry_points`         |
| Ask before starting a recording and always allow Stop.                                      | I83    | `test_role_and_credential_binding_at_entry_points`         |
| Keep app storage in the current scope.                                                      | I84    | `test_role_and_credential_binding_at_entry_points`         |
| Enable queue isolation on the app singleton.                                                | I85    | `test_role_and_credential_binding_at_entry_points`         |
| Long-running service clients stay in their originating scope.                               | I86    | `test_role_and_credential_binding_at_entry_points`         |
| Live segments use the original client.                                                      | I87    | `test_role_and_credential_binding_at_entry_points`         |
| Drop the organization on off-site file redirects.                                           | I88    | `test_role_and_credential_binding_at_entry_points`         |
| Invoke cache cleanup on sign-out.                                                           | I89    | `test_role_and_credential_binding_at_entry_points`         |
| Discard the prior gallery on identity change.                                               | I90    | `test_role_and_credential_binding_at_entry_points`         |
| Forget history in every team of the signed-out person.                                      | I91    | `signOutClearsOtherTeamsForThisPersonOnly`                 |
| Wait for a durable device identity before bundle registration.                              | I92    | `registrationWaitsForDurableDevice`                        |
| Expire downloaded views of stored scans on sign-out.                                        | I93    | `signOutDropsDownloadedViewsOnlyAfterStorage`              |
| Check live registration with the same controls as queued uploads.                           | I94    | `liveControlSharesTheQueueDeadline`                        |
| Keep live completion outages across a restart.                                              | I95    | `liveControlSharesTheQueueDeadline`                        |
| Use a durable device for live controls.                                                     | I96    | `test_role_and_credential_binding_at_entry_points`         |
| Bind live control requests to the recording account.                                        | I97    | `test_role_and_credential_binding_at_entry_points`         |
| Bind an outgoing provider request to the checked bearer.                                    | I98    | `providerRequiresSameCompanySessionAndBearer`              |
| A different company needs its own approval.                                                 | I99    | `providerRequiresSameCompanySessionAndBearer`              |
| A sign-out during the consent check stops transmission.                                     | I100   | `providerRequiresSameCompanySessionAndBearer`              |
| An email change does not change identity.                                                   | I101   | `renewByPrincipal`                                         |
| An unchanged subject from another issuer does not renew a session.                          | I102   | `renewByPrincipal`                                         |
| Do not accept a new subject under the same issuer.                                          | I103   | `renewByPrincipal`                                         |
| Rotate cookies when this phone changes its password.                                        | I104   | `passwordRotationKeepsThisPhoneOrRequestsSignIn`           |
| Check that the replacement session still works.                                             | I105   | `passwordRotationKeepsThisPhoneOrRequestsSignIn`           |
| Ask for another sign-in if the issuer ended the session.                                    | I106   | `passwordRotationKeepsThisPhoneOrRequestsSignIn`           |
| Clear both parts of the chosen site.                                                        | I107   | `clearRememberedPlaces`                                    |
| Clear recent scan and failure state.                                                        | I108   | `clearRememberedPlaces`                                    |
| Forget all remembered place names.                                                          | I109   | `clearRememberedPlaces`                                    |
| Keychain failure leaves sign-out visibly incomplete.                                        | I110   | `signOutReportsKeychainFailure`                            |
| Unmarked deletion refusal requests a fresh login.                                           | I111   | `deletionWithoutFreshnessCode`                             |
| Back cannot strand an account read.                                                         | I112   | `test_account_transitions`                                 |
| Report failed sign-out in Settings.                                                         | I113   | `test_account_transitions`                                 |
| Report failed sign-out on account screens.                                                  | I114   | `test_account_transitions`                                 |
| Reset remembered places at the account boundary.                                            | I115   | `test_account_transitions`                                 |
| Interrupted recordings can be removed with confirmation.                                    | I116   | `cleanupOnlyAfterReceipt`                                  |
| Keep ordinary HTTP retries for unmarked outages.                                            | I117   | `unmarkedBlipsKeepUploaderRetries`                         |
| A short Retry-After is not rounded up to the default delay.                                 | I118   | `shortAndCappedDeadlines`                                  |
| Wake the queue at the earliest deadline.                                                    | I119   | `earliestDeadlineResumes`                                  |
| Run the queue again without a foreground event.                                             | I120   | `test_upload_wakes`                                        |
| Live segments wait without exhausting photo retries.                                        | I121   | `test_upload_wakes`                                        |
| Check the folder before starting each upload.                                               | I122   | `test_upload_wakes`                                        |
| Accept confirmed deletion only inside this queue.                                           | I123   | `test_upload_wakes`                                        |
| Select a folder each time the pass starts.                                                  | I124   | `test_upload_wakes`                                        |
| A coalesced pass follows the latest active account.                                         | I125   | `nextPassUsesCurrentRoot`                                  |
| Never send a scan from the previous pass.                                                   | I126   | `nextPassUsesCurrentRoot`                                  |
| Defer foreground discovery during a recording.                                              | I127   | `foregroundDuringRecording`                                |
| Discard foreground results if a recording began during a read.                              | I128   | `foregroundDuringRecording`                                |
| Count the writer lifetime as part of the recording.                                         | I129   | `test_foreground_safety`                                   |
| Replay unfinished recording moves before opening inventory.                                 | I130   | `restartAtEveryRename`                                     |
| Keep the released owner mapping across a restart.                                           | I131   | `restartAtEveryRename`                                     |
| Move the pre-organization folder with the released recordings.                              | I132   | `restartAtEveryRename`                                     |
| Carry the upload state with recordings.                                                     | I133   | `restartAtEveryRename`                                     |
| Keep maps and saved phone results with their recordings.                                    | I134   | `restartAtEveryRename`                                     |
| Carry reconstruction evidence and recovery data.                                            | I135   | `restartAtEveryRename`                                     |
| Use the release folder before activation.                                                   | I136   | `offKeepsReleasedRootAndQueue`                             |
| The personal home receives recordings regardless of team selection.                         | I137   | `homeIsIndependentOfSelectedTeam`                          |
| An interim terms session does not own guest recordings.                                     | I138   | `pendingTermsCannotConvertGuestsToLegacyOwners`            |
| Never assign signed-out recordings on first sign-in.                                        | I139   | `guestRecordingsWaitForAnExplicitChoice`                   |
| Respect Keep on this phone.                                                                 | I140   | `guestRecordingsWaitForAnExplicitChoice`                   |
| Offer a retained set only once.                                                             | I141   | `guestRecordingsWaitForAnExplicitChoice`                   |
| Do not add recordings absent from the displayed list.                                       | I142   | `guestRecordingsWaitForAnExplicitChoice`                   |
| Finish an interrupted add only into the original account.                                   | I143   | `guestMoveResumesOnlyForOriginalPerson`                    |
| Finish adoption before publishing the signed-in account.                                    | I144   | `approvedIssuerMove`                                       |
| Drain upload writers before moving their files.                                             | I145   | `test_migration_precedes_publication`                      |
| Allow an explicit add from the guest list.                                                  | I146   | `test_migration_precedes_publication`                      |
| Allow a local choice from the guest list.                                                   | I147   | `test_migration_precedes_publication`                      |
| Keep retained recordings reachable.                                                         | I148   | `test_migration_precedes_publication`                      |
| Request public versions without cookies.                                                    | I149   | `guestVersionFollowsOnlyAnExplicitChoice`                  |
| Bypass HTTP caching for the public version answer.                                          | I150   | `guestVersionFollowsOnlyAnExplicitChoice`                  |
| Only send a recording version the guest accepted.                                           | I151   | `guestVersionFollowsOnlyAnExplicitChoice`                  |
| Never accept a revised version on behalf of the guest.                                      | I152   | `guestVersionFollowsOnlyAnExplicitChoice`                  |
| Send the accepted version with guest recordings.                                            | I153   | `guestVersionFollowsOnlyAnExplicitChoice`                  |
| An outage is not permission to discard the current policy.                                  | I154   | `guestVersionFollowsOnlyAnExplicitChoice`                  |
| Remember a missing rights route during this run.                                            | I155   | `disabledConsentLeavesRequestsUnchanged`                   |
| No question preflight when the server has rights switched off.                              | I156   | `disabledConsentLeavesRequestsUnchanged`                   |
| Submit the exact version of each signed-in decision.                                        | I157   | `versionedChoicesUseThePresentedVersion`                   |
| Attach guest consent on every bundle control call.                                          | I158   | `test_consent_wiring`                                      |
| Attach guest consent to scene admission.                                                    | I159   | `test_consent_wiring`                                      |
| Use versions from the signed-in privacy screen.                                             | I160   | `test_consent_wiring`                                      |
| Bind scan acceptance to the guest decision shown.                                           | I161   | `test_consent_wiring`                                      |
| Discover the published versions outside the recording path.                                 | I162   | `test_consent_wiring`                                      |
| Serialize moves with background inspection.                                                 | I163   | `test_inventory_exclusion`                                 |
| Automatic cleanup waits for the stored receipt.                                             | I164   | `partialBundleRetainsItsDelegateAndPayload`                |
| Finished guest uploads retain their receipt and stay visible.                               | I165   | `addPartialOnlyByChoice`                                   |
| Retire live guest associations before starting a new account upload.                        | I166   | `retainGuestStateOnlyAsEvidence`                           |
| Move only the recordings eligible at confirmation.                                          | I167   | `addPartialOnlyByChoice`                                   |
| Honor a Retry-After header even with an empty problem body.                                 | I168   | `only503HonorsHeaderAlone`                                 |
| Ignore Retry-After on responses other than 503.                                             | I169   | `only503HonorsHeaderAlone`                                 |
| Do not import two guest recordings under a single identifier.                               | I170   | `preservePriorGuestBindingsDuringRepair`                   |
| Keep quarantined guest folders on the original recovery path.                               | I171   | `preservePriorGuestBindingsDuringRepair`                   |
| Start a new upload for an imported recording with a guest site.                             | I172   | `preservePriorGuestBindingsDuringRepair`                   |
| Unreadable guest site metadata prevents reassignment.                                       | I173   | `preservePriorGuestBindingsDuringRepair`                   |
| Restart a guest upload awaiting a full archive after confirmation.                          | I174   | `preservePriorGuestBindingsDuringRepair`                   |
| Restart a previously rejected guest upload after confirmation.                              | I175   | `preservePriorGuestBindingsDuringRepair`                   |
| File the saved owner before replacing a lapsed session with a terms prompt.                 | I176   | `differentPersonWithTerms`                                 |
| Preserve guest origin when reopening an interim session.                                    | I177   | `pendingTermsCannotConvertGuestsToLegacyOwners`            |
| Cancelling a code keeps the earlier lapsed identity.                                        | I178   | `cancelBeforeAndAfterCode`                                 |
| Isolate a saved owner before installing a pending deletion.                                 | I179   | `pendingDeletionKeepsPriorOwner`                           |
| Preserve the prior owner across age confirmation and cancellation.                          | I180   | `cancellationAtAgeKeepsOwner`                              |
| Finish the durable move before committing a replacement to the Keychain.                    | I181   | `interruptionBeforeSavingTermsSession`                     |
| Subjects match byte for byte.                                                               | I182   | `subjectComparisonUsesExactBytes`                          |
| A direct replacement cannot inherit another principal’s release tree.                       | I183   | `subjectComparisonUsesExactBytes`                          |
| Only hosted sessions can import from the old issuer.                                        | I184   | `otherIssuerPairsStaySeparate`                             |
| Require the exact configured hosted issuer.                                                 | I185   | `otherIssuerPairsStaySeparate`                             |
| The old folder must have the same subject as the accepted session.                          | I186   | `unacceptedReplacementCannotAdopt`                         |
| Use the configured former origin and only the forward migration.                            | I187   | `approvedIssuerMove`                                       |
| Restore access with the previous issuer if saving the new session was interrupted.          | I188   | `issuerMoveSurvivesKeychainInterruption`                   |
| Recover already filed folders on a later accepted sign-in.                                  | I189   | `approvedMoveAfterEarlierFiling`                           |
| Leave the release inventory and queue in place while account features are off.              | I190   | `retainReleasedLayoutWhenServicesAreOff`                   |
| Check the profile of a returning lapsed user.                                               | I191   | `identityCannotChangeProfileOnRenewedLogin`                |
| Reject a different profile for an established identity.                                     | I192   | `identityCannotChangeProfileOnRenewedLogin`                |
| Cancellation wins over an outstanding replacement sign-in.                                  | I193   | `cancelDuringReplacementAdmission`                         |
| Offer an unregistered recording even without a phone credential and use a fresh identifier. | I194   | `noDeviceCredentialOffersTheWaitingScan`                   |
| A stored scan marker prevents another upload.                                               | I195   | `finishedOrUnreadableReceiptsStayVisible`                  |
| A damaged receipt stays on the visible phone list.                                          | I196   | `finishedOrUnreadableReceiptsStayVisible`                  |
| A receipt arriving before confirmation takes precedence over an earlier offer.              | I197   | `guestCompletionWinsWhileDeciding`                         |
| Only the displayed account offer can authorize an import.                                   | I198   | `addBelongsToThePresentedOffer`                            |
| Journal fresh IDs before moving any files and recover only to the confirmed account.        | I199   | `restartDuringConfirmedImport`                             |
| Do not resume guest multipart state, backoff or processing requests as an account.          | I200   | `addPartialOnlyByChoice`                                   |
| Detach the former guest place before publishing the new capture.                            | I201   | `restartDuringConfirmedImport`                             |
| Remove the old active place association when adopting a recording.                          | I202   | `addPartialOnlyByChoice`                                   |
| Remove the old cloud target while retaining the local result.                               | I203   | `addPartialOnlyByChoice`                                   |
| Ignore a legacy guest place embedded in an imported recording.                              | I204   | `addPartialOnlyByChoice`                                   |
| Do not attach an imported recording to a guest site.                                        | I205   | `addPartialOnlyByChoice`                                   |
| Reclaim retired staging after the new storage receipt.                                      | I206   | `retireStagingOnlyAfterReceipt`                            |
| Allow at least one second between scheduled attempts.                                       | I207   | `boundEveryRetryHeader`                                    |
| Use the normal retry interval for malformed or overflowing seconds.                         | I208   | `boundEveryRetryHeader`                                    |
| A recording blocks foreground changes before resolving its directory.                       | I209   | `cameraOwnsRootFromSelectionToEnd`                         |
| Transfer the reservation to the writer without an unguarded gap.                            | I210   | `cameraOwnsRootFromSelectionToEnd`                         |
| Reserve the writer synchronously before waiting for camera readiness.                       | I211   | `test_camera_reserves_before_start`                        |
| Release the reservation when camera startup is cancelled.                                   | I212   | `test_camera_reserves_before_start`                        |
| Release the recording guard after saving.                                                   | I213   | `test_camera_reserves_before_start`                        |
| A direct principal replacement isolates the saved queue even without a profile.             | I214   | `replacementWithoutProfilesStillProtectsSavedOwner`        |
| Preserve the local model job and progress under the new recording ID.                       | I215   | `importedModelKeepsItsLocalJob`                            |
| Close an outstanding recording offer if the session lapses.                                 | I216   | `lapseDuringOfferAllowsRenewal`                            |
| Do not present a recording offer to an expired session on launch.                           | I217   | `lapseDuringOfferAllowsRenewal`                            |
| Offer pending recordings again on renewed sign-in to the same account.                      | I218   | `lapseDuringOfferAllowsRenewal`                            |
| Dismiss the list after recovery completes the last import.                                  | I219   | `finishedMoveClosesGuestList`                              |
