"""Compare first-party Swift data paths and required reasons with the app resource."""

import plistlib
import re
import unittest
from pathlib import Path

IOS = Path(__file__).resolve().parents[1]
APP = IOS / "App"
RESOURCE = APP / "PrivacyInfo.xcprivacy"

REASONS = {
    "UserDefaults": ("CA92.1", r"UserDefaults|@AppStorage"),
    "FileTimestamp": (
        "C617.1",
        r"creationDate|modificationDate|contentModificationDate|attributesOfItem",
    ),
    "DiskSpace": (
        "E174.1",
        r"volumeAvailableCapacity|systemFreeSize|attributesOfFileSystem|statfs",
    ),
    "SystemBootTime": ("35F9.1", r"systemUptime|mach_absolute_time|kern\.boottime"),
    "ActiveKeyboards": ("3EC4.1", r"activeInputModes"),
}

DATA = {
    "EmailAddress": r"email-otp|InvitationInput",
    "Name": r'write\("people/me".*"name"',
    "UserID": r"X-Person",
    "DeviceID": r"X-Hex-Phone-Instance",
    "PreciseLocation": r"PlaceLocation\(latitude:",
    "PhotosorVideos": r"rgb\.mov",
    "EnvironmentScanning": r"mesh\.ply",
    "OtherUserContent": r"AskRequest",
    "ProductInteraction": r"privacy/agree",
    "PerformanceData": r"reportUpload\(",
    "AudioData": r"publish\(audioTrack:|setMicrophone\(enabled: true|AVAssetWriterInput\(mediaType: \.audio",
    "Contacts": r"CNContactStore",
    "PaymentInfo": r"PKPaymentRequest",
    "Health": r"HKHealthStore",
}


def sources():
    files = [*APP.glob("*.swift"), *(APP / "Support").glob("*.swift")]
    files.extend((IOS / "Modules").glob("*/Sources/**/*.swift"))
    return "\n".join(path.read_text() for path in files)


class ManifestTests(unittest.TestCase):
    def test_reasons(self):
        manifest = plistlib.loads(RESOURCE.read_bytes())
        swift = sources()
        expected = {
            "NSPrivacyAccessedAPICategory" + name: [reason]
            for name, (reason, evidence) in REASONS.items()
            if re.search(evidence, swift)
        }
        actual = {
            row["NSPrivacyAccessedAPIType"]: row["NSPrivacyAccessedAPITypeReasons"]
            for row in manifest["NSPrivacyAccessedAPITypes"]
        }
        self.assertEqual(actual, expected)

    def test_data(self):
        manifest = plistlib.loads(RESOURCE.read_bytes())
        swift = sources()
        expected = {
            "NSPrivacyCollectedDataType" + name
            for name, evidence in DATA.items()
            if re.search(evidence, swift)
        }
        rows = manifest["NSPrivacyCollectedDataTypes"]
        self.assertEqual({row["NSPrivacyCollectedDataType"] for row in rows}, expected)
        self.assertFalse(manifest["NSPrivacyTracking"])
        self.assertFalse(manifest["NSPrivacyTrackingDomains"])
        self.assertNotRegex(swift, r"ATTrackingManager|ASIdentifierManager")
        for row in rows:
            self.assertTrue(row["NSPrivacyCollectedDataTypeLinked"])
            self.assertFalse(row["NSPrivacyCollectedDataTypeTracking"])
            self.assertEqual(
                row["NSPrivacyCollectedDataTypePurposes"],
                ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
            )

    def test_credentials_and_provider_entry_points(self):
        home = (APP / "HomeScreen.swift").read_text()
        self.assertIn("if testingAvailable && testing { credentials", home)
        providers = (APP / "Support/PieceProviders.swift").read_text()
        self.assertIn("transport: ProviderAccess(", providers)
        self.assertIn(
            "AccountKeeper.shared.session?.allowsProvider != false", providers
        )
        account = (APP / "Support/PhoneAccount.swift").read_text()
        self.assertIn("kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly", account)
        self.assertNotRegex(account, r"NSLog|print\(|UserDefaults|@AppStorage")
        self.assertIn("config.urlCache = nil", account)
        self.assertIn("completionHandler(nil)", account)

    def test_customer_controls(self):
        settings = (APP / "AccountScreen.swift").read_text()
        self.assertIn("if team.managesPeople", settings)
        self.assertIn("PhoneRole.allCases.filter { team.canInvite($0) }", settings)
        self.assertIn("if account.auth?.hosted == true", settings)
        self.assertIn("if let privacy = account.privacy", settings)
        self.assertIn("Toggle(choice.name,", settings)
        self.assertIn("impact.eraseAt", settings)
        self.assertIn("ExitTeam.decisions", settings)
        self.assertEqual(settings.count("account.resolvePending()"), 2)
        self.assertIn("account.webDeletion", settings)
        self.assertNotRegex(
            settings.lower(), r"checkout|purchase|upgrade|\bprice\b|billing/open"
        )
        legacy = (APP / "AccountSection.swift").read_text()
        self.assertIn("account.webDeletion", legacy)
        self.assertIn("account.factor(", legacy)
        self.assertIn("account.profile != nil", legacy)
        self.assertIn("account.remove(", legacy)
        self.assertIn("PhoneAccount.shared.pending", (APP / "HexApp.swift").read_text())

    def test_role_and_credential_binding_at_entry_points(self):
        def source(name):
            return (APP / (name + ".swift")).read_text()

        self.assertEqual(
            source("HomeScreen").count("canScan && PhoneAccount.shared.canScan"), 2
        )
        self.assertIn(
            "!model.recording && !ScanConsent.accepted()", source("CameraScreen")
        )
        self.assertIn(
            "!model.recording && !PhoneAccount.shared.canScan", source("CameraScreen")
        )
        self.assertIn(
            "homes.root(for: AccountKeeper.shared.session)",
            source("Support/LaunchMode"),
        )
        self.assertIn(
            "CaptureUploadQueue(scoped: true)", source("Support/CaptureUploadQueue")
        )
        self.assertIn(
            "AccountKeeper.shared.token(for: scope)", source("Support/PieceProviders")
        )
        self.assertIn("token: { config.writeToken }", source("SharedSessionRecorder"))
        self.assertIn(
            'clean.setValue(nil, forHTTPHeaderField: "X-Organization")',
            source("Support/PhoneReads"),
        )
        self.assertIn("AccountCache.clear(base:", source("Support/PhoneAccount"))
        self.assertIn(".id(PhoneAccount.shared.scope)", source("HexApp"))
        self.assertIn(
            "control: AccountUploadTransport(inner: PhoneHistory.UploadTransport()",
            source("SharedSessionRecorder"),
        )
        self.assertIn("binding: config.scope", source("SharedSessionRecorder"))

    def test_account_transitions(self):
        screen = (APP / "AccountScreen.swift").read_text()
        self.assertIn(
            ".disabled(busy)",
            screen.split("account.back")[1].split("Text(destination")[0],
        )
        self.assertIn("account.signOutFailed", screen)
        self.assertIn(
            "account.signOutFailed", (APP / "AccountSection.swift").read_text()
        )
        account = (APP / "Support/PhoneAccount.swift").read_text()
        self.assertIn("AccountCache.clearPlaces()", account)

    def test_upload_wakes(self):
        queue = (APP / "Support/CaptureUploadQueue.swift").read_text()
        self.assertIn("wake.schedule(deadline)", queue)
        self.assertGreaterEqual(queue.count("schedule(book)"), 3)
        self.assertIn(
            "if let outage = error as? UploadOutage",
            (APP / "Support/LiveSegments.swift").read_text(),
        )
        self.assertIn(
            "await CaptureUploadQueue.shared.resumeQueued(models: .shared)",
            (APP / "HexApp.swift").read_text(),
        )
        self.assertIn("let root = passRoot(requested)", queue)
        self.assertIn("guard owns(capture), !capture.interrupted", queue)
        self.assertIn("guard owns(capture), !capture.quarantined", queue)

    def test_foreground_safety(self):
        app = (APP / "HexApp.swift").read_text()
        self.assertIn("scenePhase == .active && !RoomActivity.shared.recording", app)
        account = (APP / "Support/PhoneAccount.swift").read_text()
        self.assertIn(
            "RoomActivity.shared.recording || RecordingDirectories.shared.hasActive",
            account,
        )
        self.assertGreaterEqual(account.count("try checkAdmission(attempt)"), 3)

    def test_migration_precedes_publication(self):
        account = (APP / "Support/PhoneAccount.swift").read_text()
        self.assertIn("try homes.activate(previous:", account)
        self.assertIn("await CaptureUploadQueue.shared.prepareMove()", account)
        self.assertIn("keeper.session == current", account)
        screen = (APP / "AccountScreen.swift").read_text()
        self.assertIn('Button("Add to this account")', screen)
        self.assertIn('Button("Keep on this phone")', screen)
        self.assertIn('row("On this phone")', screen)

    def test_consent_wiring(self):
        support = APP / "Support"
        self.assertIn(
            "try GuestConsent.shared.apply(to:",
            (support / "AccountUpload.swift").read_text(),
        )
        self.assertIn(
            "GuestConsent.shared.apply(to:", (support / "SceneHTTP.swift").read_text()
        )
        self.assertIn(
            "version: current.privacy?.versions?",
            (support / "PhoneAccount.swift").read_text(),
        )
        self.assertIn(
            "GuestConsent.shared.accept(", (APP / "CameraScreen.swift").read_text()
        )
        self.assertIn(
            "await PhoneAccount.shared.discoverServices()",
            (APP / "HexApp.swift").read_text(),
        )

    def test_inventory_exclusion(self):
        homes = (APP / "Support/RecordingHomes.swift").read_text()
        self.assertIn("try CaptureInventory.relocating", homes)

    def test_camera_reserves_before_start(self):
        source = (APP / "SharedSessionRecorder.swift").read_text()
        start = source.split("func toggleRecording()", 1)[1].split(
            "func pollFailure()", 1
        )[0]
        self.assertIn(
            "RecordingDirectories.shared.reserve { LaunchMode.current.captureRoot }",
            start,
        )
        self.assertLess(start.index("shared.reserve"), start.index("starting = Task"))
        self.assertIn(
            "if self.directory != directory { RecordingDirectories.shared.end(directory)",
            start,
        )
        self.assertIn(
            "if let directory { RecordingDirectories.shared.end(directory)", source
        )
