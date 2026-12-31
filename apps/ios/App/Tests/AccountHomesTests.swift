import Foundation
import Testing
import Upload
@testable import AppSupport

struct AccountHomesTests {
  let support = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  let person = UUID(), org = UUID()
  let fm = FileManager.default
  var legacy: AccountSession {
    let claims = Data(#"{"sub":"example","iss":"first","exp":4000000000}"#.utf8).base64EncodedString()
    return AccountSession(cookies: [:], jwt: "x." + claims + ".x", email: "test@example.com")
  }
  var current: AccountSession {
    var session = legacy
    session.profile = PhoneProfile(id: person, name: "Example", homeOrganizationId: org,
      organization: .init(id: org, name: "Demo", role: .owner, suspended: false, plan: "test"))
    return session
  }
  func seed(_ base: URL, id: String) throws {
    for name in ["Uploads", "ScanData", "ScanRecovery", "PhoneResults", "PlaceMaps", "Captures"] {
      let folder = base.appendingPathComponent(name + "/" + id)
      try fm.createDirectory(at: folder, withIntermediateDirectories: true)
      try Data(id.utf8).write(to: folder.appendingPathComponent("sample"))
    }
  }
  func expectOne(_ id: String, in bases: [URL]) throws {
    for name in ["Uploads", "ScanData", "ScanRecovery", "PhoneResults", "PlaceMaps", "Captures"] {
      let files = bases.map { $0.appendingPathComponent(name + "/" + id + "/sample") }
      let present = files.filter { fm.fileExists(atPath: $0.path) }
      #expect(present.count == 1)
      let file = try #require(present.first)
      #expect(try Data(contentsOf: file) == Data(id.utf8))
    }
  }

  @Test func offKeepsReleasedRootAndQueue() throws {
    defer { try? fm.removeItem(at: support) }
    let homes = RecordingHomes(support: support)
    try seed(support, id: "one")
    for session in [nil, legacy] {
      let root = try homes.root(for: session)
      #expect(root.path == support.appendingPathComponent("Captures").path)
      let row = LocalCapture(directory: root.appendingPathComponent("one"), upload: nil)
      #expect(row.uploadDirectory.path == support.appendingPathComponent("Uploads/one").path)
      #expect(row.belongs(to: root))
      #expect(try CaptureInventory.list(at: root, forPlaces: true).map(\.id) == ["one"])
    }
    #expect(!fm.fileExists(atPath: support.appendingPathComponent("Accounts").path))
  }

  @Test func restartAtEveryRename() throws {
    defer { try? fm.removeItem(at: support) }
    var interrupted = 0
    for cut in 1...32 {
      let base = support.appendingPathComponent(String(cut))
      let homes = RecordingHomes(support: base)
      let old = base.appendingPathComponent("Accounts/" + legacy.scope)
      let home = base.appendingPathComponent("Accounts/" + current.scope)
      try seed(base, id: "released")
      try seed(old, id: "earlier")
      var steps = 0
      do {
        try homes.activate(previous: legacy, current: current) {
          steps += 1
          if cut == steps { throw CancellationError() }
        }
      } catch is CancellationError { interrupted += 1 }
      for id in ["released", "earlier"] { try expectOne(id, in: [base, old, home]) }
      let restarted = RecordingHomes(support: base)
      let resumed = try restarted.root(for: legacy)
      #expect(resumed.path == home.appendingPathComponent("Captures").path)
      try restarted.activate(previous: legacy, current: current)
      #expect(try restarted.root(for: current).path == resumed.path)
      #expect(Set(try CaptureInventory.list(at: resumed, forPlaces: true).map(\.id)) == ["released", "earlier"])
      for id in ["released", "earlier"] { try expectOne(id, in: [home]) }
      #expect(try restarted.root(for: nil).path != resumed.path)
      if steps < cut { break }
    }
    #expect(interrupted >= 12)
  }
}

extension AccountHomesTests {
  @Test func guestRecordingsWaitForAnExplicitChoice() throws {
    defer { try? fm.removeItem(at: support) }
    let homes = RecordingHomes(support: support)
    try seed(support, id: "guest")
    try homes.activate(previous: nil, current: current)
    let guest = try homes.root(for: nil)
    let personal = try homes.root(for: current)
    #expect(try CaptureInventory.list(at: personal, forPlaces: true).isEmpty)
    let offer = try homes.guestList()
    #expect(offer.ask && offer.ids == ["guest"])
    try homes.decide(offer, add: false, session: current)
    let retained = try homes.guestList()
    #expect(!retained.ask && retained.ids == ["guest"])
    var other = current
    other.profile = AccountHomesTests().current.profile
    try homes.activate(previous: nil, current: other)
    #expect(try CaptureInventory.list(at: homes.root(for: other), forPlaces: true).isEmpty)
    #expect(try CaptureInventory.list(at: guest, forPlaces: true).count == 1)
    #expect(throws: AccountError.unavailable) { try homes.decide(retained, add: true, session: legacy) }
    try seed(guest.deletingLastPathComponent(), id: "next")
    #expect(throws: AccountError.unavailable) { try homes.decide(retained, add: true, session: current) }
    let changed = try homes.guestList()
    #expect(changed.ask)
    try homes.decide(changed, add: true, session: current)
    #expect(try homes.guestList().ids.isEmpty)
    #expect(Set(try CaptureInventory.list(at: personal, forPlaces: true).map(\.id)) == ["guest", "next"])
  }

  @Test func guestMoveResumesOnlyForOriginalPerson() throws {
    defer { try? fm.removeItem(at: support) }
    for cut in 1...12 {
      let base = support.appendingPathComponent(String(cut))
      let homes = RecordingHomes(support: base)
      try seed(base, id: "guest")
      try homes.activate(previous: nil, current: current)
      let offer = try homes.guestList()
      var steps = 0
      do {
        try homes.decide(offer, add: true, session: current) {
          steps += 1
          if steps == cut { throw CancellationError() }
        }
      } catch is CancellationError {}
      let other = AccountHomesTests().current
      let reopened = RecordingHomes(support: base)
      #expect(try CaptureInventory.list(at: reopened.root(for: other), forPlaces: true).isEmpty)
      #expect(try reopened.guestList().ids.isEmpty)
      try expectOne("guest", in: [reopened.root(for: current).deletingLastPathComponent()])
      if steps < cut { break }
    }
  }
}

extension AccountHomesTests {
  @Test @MainActor func pendingTermsCannotConvertGuestsToLegacyOwners() async throws {
    let flow = AccountTransitionTests()
    defer { flow.clean(); try? fm.removeItem(at: support) }
    let first = flow.app(flow.login("first", issuer: flow.old, hosted: false)
      + [(200, flow.pending), (200, flow.ready)])
    try await flow.verify(first)
    #expect(first.pending?.blocked == true)
    // Reopen the pending session against an inventory from before the first move.
    let homes = RecordingHomes(support: support)
    try seed(support, id: "guest")
    let resumed = flow.app([(204, "")] + flow.admitted(person), storage: homes)
    try await resumed.resolvePending()
    #expect(try homes.guestList().ids == ["guest"])
    #expect(try CaptureInventory.list(at: homes.root(for: flow.keeper.session), forPlaces: true).isEmpty)
    #expect(resumed.guestOffer?.ids == ["guest"])
  }

  @Test func homeIsIndependentOfSelectedTeam() throws {
    defer { try? fm.removeItem(at: support) }
    let homes = RecordingHomes(support: support)
    var selected = current
    selected.profile = PhoneProfile(id: person, name: "Example", homeOrganizationId: org,
      organization: .init(id: UUID(), name: "Team", role: .editor, suspended: false, plan: "test"))
    try seed(support, id: "personal")
    try homes.activate(previous: legacy, current: selected)
    #expect(try CaptureInventory.list(at: homes.root(for: selected), forPlaces: true).isEmpty)
    #expect(try CaptureInventory.list(at: homes.root(for: current), forPlaces: true).map(\.id) == ["personal"])
  }
}

extension AccountHomesTests {
  @Test func partialBundleRetainsItsDelegateAndPayload() throws {
    defer { try? fm.removeItem(at: support) }
    let fixture = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Fixtures/bundles/yard-small/bundle")
    let homes = RecordingHomes(support: support)
    let root = try homes.root(for: legacy)
    let scan = UUID()
    let folder = root.appendingPathComponent(scan.uuidString)
    try fm.createDirectory(at: root, withIntermediateDirectories: true)
    try fm.copyItem(at: fixture, to: folder)
    let directory = LocalCapture(directory: folder, upload: nil).uploadDirectory
    try fm.createDirectory(at: directory, withIntermediateDirectories: true)
    var state = try UploadState(name: "Example", totalBytes: 6 << 20)
    state.bundleID = scan
    state.apiBase = "https://example.com/api/v1"
    state.captureID = UUID().uuidString
    state.fileID = UUID().uuidString
    state.partSize = 5 << 20
    try state.acknowledge(part: 1, etag: "part")
    try state.save(to: directory.appendingPathComponent("upload.json"))
    let before = try #require(try CaptureInventory.backgroundCapture(at: root, identifier: state.sessionIdentifier))
    #expect(before.upload == state)
    try homes.activate(previous: legacy, current: current)
    let home = try homes.root(for: current)
    let row = try #require(try CaptureInventory.backgroundCapture(at: home, identifier: state.sessionIdentifier))
    #expect(row.upload == state)
    #expect(try CaptureInventory.backgroundCapture(at: root, identifier: state.sessionIdentifier) == nil)
    StoredScans.clear(row)
    #expect(fm.fileExists(atPath: row.directory.appendingPathComponent("rgb.mov").path))
    #expect(try Data(contentsOf: row.directory.appendingPathComponent("frames.jsonl")) ==
      Data(contentsOf: fixture.appendingPathComponent("frames.jsonl")))
  }
}

extension AccountHomesTests {
  @Test func retainGuestStateOnlyAsEvidence() throws {
    defer { try? fm.removeItem(at: support) }
    let homes = RecordingHomes(support: support)
    try seed(support, id: "local")
    try seed(support, id: "registered")
    try seed(support, id: "live")
    let file = support.appendingPathComponent("Uploads/registered/upload.json")
    var state = try UploadState(name: "Example", totalBytes: 20)
    state.apiBase = "https://example.com/api/v1"
    state.captureID = UUID().uuidString
    try state.save(to: file)
    try ScanVisit(sceneID: UUID(), name: "Example").save(support.appendingPathComponent("Captures/live"))
    try homes.activate(previous: nil, current: current)
    let shown = try homes.guestList()
    #expect(shown.available == ["live", "local", "registered"])
    #expect(shown.restart == ["live", "registered"])
    let guest = try homes.root(for: nil).deletingLastPathComponent()
    #expect(try UploadState.load(from: guest.appendingPathComponent("Uploads/registered/upload.json")) == state)
    try homes.decide(shown, add: true, session: current)
    let retained = try homes.guestList()
    #expect(retained.ids.isEmpty && !retained.ask)
    let personal = try homes.root(for: current)
    let added = try CaptureInventory.list(at: personal, forPlaces: true)
    #expect(added.count == 3 && added.contains { $0.id == "local" })
    #expect(added.allSatisfy { $0.upload == nil && ScanVisit.read($0.directory)?.sceneID == nil })
    let prior = added.compactMap { try? UploadState.load(from: $0.uploadDirectory.appendingPathComponent("Previous/upload.json")) }
    #expect(prior == [state])
  }
}

extension AccountHomesTests {
  @Test func preservePriorGuestBindingsDuringRepair() throws {
    defer { try? fm.removeItem(at: support) }
    let homes = RecordingHomes(support: support)
    for id in ["interrupted", "site", "rebuilding", "rejected", "damaged", "duplicate"] {
      try seed(support, id: id)
    }
    try seed(support.appendingPathComponent("Quarantine"), id: "duplicate")
    try seed(support.appendingPathComponent("Quarantine"), id: "standalone")
    let info = CaptureDetails(siteID: UUID(), duration: 1)
    try JSONEncoder().encode(info).write(to: support.appendingPathComponent("Captures/site/capture-info.json"))
    try Data([1]).write(to: support.appendingPathComponent("Captures/damaged/capture-info.json"))
    try Data([1]).write(to: support.appendingPathComponent("Uploads/rebuilding/" + FullArchive.marker))
    try Data([1]).write(to: support.appendingPathComponent("Uploads/rejected/upload.rejected-1.json"))
    try homes.activate(previous: nil, current: current)
    let shown = try homes.guestList()
    #expect(shown.available == ["interrupted", "rebuilding", "rejected", "site"])
    #expect(shown.restart == ["rebuilding", "rejected", "site"])
    #expect(shown.recordings.count == 8)
  }
}
