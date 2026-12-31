import Capture
import Foundation
import Testing
import Upload
@testable import AppSupport

extension AccountTransitionTests {
  func partiallyUploaded(_ id: UUID, completed: Bool = false) throws -> UploadState {
    let sample = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Fixtures/bundles/yard-small/bundle")
    let root = try homes.root(for: keeper.session)
    let folder = root.appendingPathComponent(id.uuidString)
    try files.fm.createDirectory(at: root, withIntermediateDirectories: true)
    try files.fm.copyItem(at: sample, to: folder)
    let capture = LocalCapture(directory: folder, upload: nil)
    let info = CaptureDetails(siteName: "Example", siteID: UUID(), duration: 3)
    try JSONEncoder().encode(info).write(to: folder.appendingPathComponent("capture-info.json"))
    let visit = ScanVisit(sceneID: UUID(), name: "Test")
    try visit.save(folder)
    try JSONEncoder().encode(visit).write(to: folder.appendingPathComponent("place.json"))
    try CloudSplatRecord(siteID: UUID(), scanID: id).save(for: capture)
    try CloudRefineIntent.confirm(for: capture)
    var state = try UploadState(bundleID: id, name: "Example", totalBytes: 6 << 20)
    state.apiBase = next + "/api/v1"
    state.captureID = UUID().uuidString
    state.siteID = info.siteID
    state.fileID = UUID().uuidString
    state.partSize = 5 << 20
    try state.acknowledge(part: 1, etag: "ack")
    if completed {
      try state.acknowledge(part: 2, etag: "ack-two")
      state.storedInCloud = true
    }
    try state.save(to: capture.uploadDirectory.appendingPathComponent("upload.json"))
    try Data([1, 2, 3]).write(to: capture.uploadDirectory.appendingPathComponent("capture.hexcap"))
    var book = UploadRetryBook(started: Date())
    book.failed(UploadOutage(seconds: 600, database: true), now: Date())
    book.save(capture.uploadDirectory)
    return state
  }

  @Test func addPartialOnlyByChoice() async throws {
    defer { clean() }
    let a = app(login("first", issuer: old, hosted: false) +
      [(404, ""), (200, ready), (404, ""), (204, "")])
    try await verify(a)
    let id = UUID(), done = UUID()
    let partial = try partiallyUploaded(id)
    let stored = try partiallyUploaded(done, completed: true)
    await a.signOut()
    let admitted = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(admitted)
    let offer = try #require(admitted.guestOffer)
    #expect(offer.available == [id.uuidString])
    #expect(try ids(keeper.session).isEmpty)
    try await admitted.decideGuests(add: false, offer: offer)
    #expect(try ids(keeper.session).isEmpty)
    #expect(try !homes.guestList().ask)
    admitted.showGuestRecordings(automatic: false)
    let later = try #require(admitted.guestOffer)
    try await admitted.decideGuests(add: true, offer: later)
    let remaining = try homes.guestList()
    #expect(remaining.ids == [done.uuidString] && !remaining.ask)
    #expect(remaining.recordings.first?.upload == stored)
    #expect(admitted.hasGuestRecordings)
    let root = try homes.root(for: keeper.session)
    let rows = try CaptureInventory.list(at: root, forPlaces: true)
    #expect(rows.count == 1)
    let added = try #require(rows.first)
    #expect(UUID(uuidString: added.id) != partial.bundleID)
    #expect(added.upload == nil && !added.interrupted && added.hasVideo)
    #expect(added.details?.siteID == nil)
    #expect(ScanVisit.read(added.directory)?.sceneID == nil)
    #expect(added.cloudSplat == nil)
    #expect(!CloudRefineIntent.pending(for: added))
    #expect(UploadRetryBook.load(added.uploadDirectory) == nil)
    #expect(try CaptureInventory.backgroundCapture(at: root, identifier: partial.sessionIdentifier) == nil)
    #expect(try CaptureInventory.backgroundCapture(at: homes.root(for: nil), identifier: partial.sessionIdentifier) == nil)

    // Drive the actual preparer through registration, then simulate a service interruption.
    let key = keeper
    let api = URL(string: next + "/api/v1")!
    let server = PhoneServer([(200, #"{"have":[]}"#), (503, #"{"code":"database_unavailable"}"#)])
    let queue = CaptureUploadQueue(fixtureAPI: nil)
    queue.apiRoot = { api }
    queue.credential = { key.token(for: key.scope) }
    queue.uploadTransport = AccountUploadTransport(inner: server, directory: added.uploadDirectory,
      binding: key.scope, keeper: key)
    await queue.enqueue(added)
    let calls = await server.requests
    let begin = try #require(calls.first { $0.httpMethod == "PUT" })
    #expect(begin.url?.lastPathComponent == added.id)
    #expect(begin.value(forHTTPHeaderField: "Authorization") == "Bearer " + key.token(for: key.scope))
    #expect(begin.value(forHTTPHeaderField: "X-Organization") == files.org.uuidString.lowercased())
    let body = try #require(begin.httpBody)
    #expect((try JSONSerialization.jsonObject(with: body) as? [String: Any])?["siteId"] == nil)
    let fresh = try UploadState.load(from: added.uploadDirectory.appendingPathComponent("upload.json"))
    #expect(fresh.bundleID != partial.bundleID && fresh.completed.isEmpty && fresh.captureID == nil)
    #expect(fresh.sessionIdentifier != partial.sessionIdentifier && fresh.siteID == nil)
    #expect(added.hasVideo)
  }

  @Test func guestWithoutAKeyCanFinishSignIn() async throws {
    defer { clean() }
    let id = UUID()
    _ = try partiallyUploaded(id)
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person) + [(204, "")])
    try await verify(a)
    #expect(a.guestOffer?.available == [id.uuidString])
    let shown = try #require(a.guestOffer)
    try await a.decideGuests(add: false, offer: shown)
    await a.signOut()
    let b = app(login("second", issuer: next, hosted: true) + admitted(UUID()))
    try await verify(b)
    #expect(b.guestOffer == nil && b.hasGuestRecordings)
    #expect(try ids(keeper.session).isEmpty)
    #expect(try ids(nil) == [id.uuidString])
  }

  @Test func guestCompletionWinsWhileDeciding() async throws {
    defer { clean() }
    let id = UUID()
    var state = try partiallyUploaded(id)
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(a)
    let shown = try #require(a.guestOffer)
    let row = try #require(shown.recordings.first)
    try state.acknowledge(part: 2, etag: "last")
    state.storedInCloud = true
    try state.save(to: row.uploadDirectory.appendingPathComponent("upload.json"))
    await #expect(throws: AccountError.unavailable) { try await a.decideGuests(add: true, offer: shown) }
    #expect(try ids(keeper.session).isEmpty)
    #expect(try homes.guestList().recordings.first?.upload == state)
  }
}

extension AccountTransitionTests {
  @Test func restartDuringConfirmedImport() async throws {
    for cut in 1...24 {
      let flow = AccountTransitionTests()
      defer { flow.clean() }
      let id = UUID()
      _ = try flow.partiallyUploaded(id)
      let a = flow.app(flow.login("first", issuer: flow.next, hosted: true) + flow.admitted(flow.files.person) + [(204, "")])
      try await flow.verify(a)
      let list = try #require(a.guestOffer)
      let original = try #require(list.recordings.first)
      let movie = try Data(contentsOf: original.directory.appendingPathComponent("rgb.mov"))
      let session = try #require(flow.keeper.session)
      var steps = 0
      do {
        try flow.homes.decide(list, add: true, session: session) {
          steps += 1
          if steps == cut { throw CancellationError() }
        }
      } catch is CancellationError {}
      await a.signOut()
      let b = flow.app(flow.login("second", issuer: flow.next, hosted: true) + flow.admitted(UUID()))
      try await flow.verify(b)
      #expect(try flow.ids(flow.keeper.session).isEmpty)
      #expect(try flow.ids(nil).isEmpty)
      let root = try flow.homes.root(for: session)
      let rows = try CaptureInventory.list(at: root, forPlaces: true)
      #expect(rows.count == 1)
      let added = try #require(rows.first)
      #expect(added.id != id.uuidString && added.upload == nil)
      #expect(try Data(contentsOf: added.directory.appendingPathComponent("rgb.mov")) == movie)
      #expect(added.details?.siteID == nil && ScanVisit.read(added.directory)?.sceneID == nil)
      #expect(!CloudRefineIntent.pending(for: added))
      if steps < cut { break }
    }
  }
}

extension AccountTransitionTests {
  @Test func noDeviceCredentialOffersTheWaitingScan() async throws {
    defer { clean() }
    let id = UUID()
    let sample = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Fixtures/bundles/yard-small/bundle")
    let root = try homes.root(for: nil)
    try files.fm.createDirectory(at: root, withIntermediateDirectories: true)
    try files.fm.copyItem(at: sample, to: root.appendingPathComponent(id.uuidString))
    let row = try #require(try CaptureInventory.list(at: root, forPlaces: true).first)
    let queue = CaptureUploadQueue(fixtureAPI: nil)
    queue.credential = { "" }
    let server = PhoneServer()
    queue.uploadTransport = server
    await queue.enqueue(row)
    #expect(queue.issues[row.id] == "Sign in")
    #expect(await server.requests.isEmpty)
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(a)
    let offer = try #require(a.guestOffer)
    #expect(offer.ids == [id.uuidString] && offer.ask)
    try await a.decideGuests(add: true, offer: offer)
    let added = try ids(keeper.session)
    #expect(added.count == 1 && added.first != id.uuidString)
    #expect(try ids(nil).isEmpty)
  }

  @Test func addBelongsToThePresentedOffer() async throws {
    defer { clean() }
    let id = UUID()
    _ = try partiallyUploaded(id)
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person) + [(204, "")])
    try await verify(a)
    let old = try #require(a.guestOffer)
    await a.signOut()
    let b = app(login("second", issuer: next, hosted: true) + admitted(UUID()))
    try await verify(b)
    #expect(b.guestOffer != nil)
    await #expect(throws: AccountError.unavailable) { try await b.decideGuests(add: true, offer: old) }
    #expect(try ids(keeper.session).isEmpty)
    #expect(try ids(nil) == [id.uuidString])
  }

  @Test func finishedOrUnreadableReceiptsStayVisible() async throws {
    defer { clean() }
    let stored = UUID(), damaged = UUID()
    _ = try partiallyUploaded(stored)
    _ = try partiallyUploaded(damaged)
    let root = try homes.root(for: nil)
    let folder = root.appendingPathComponent(stored.uuidString)
    let copy = StoredScan(captureID: UUID(), bytes: 32)
    try JSONEncoder().encode(copy).write(to: folder.appendingPathComponent(StoredScan.file))
    let invalid = LocalCapture(directory: root.appendingPathComponent(damaged.uuidString), upload: nil)
    try Data([0]).write(to: invalid.uploadDirectory.appendingPathComponent("upload.json"))
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(a)
    #expect(a.guestOffer == nil && a.hasGuestRecordings)
    a.showGuestRecordings(automatic: false)
    let offer = try #require(a.guestOffer)
    #expect(offer.available.isEmpty && offer.ids.count == 2)
    #expect(try ids(keeper.session).isEmpty)
  }
}

extension AccountTransitionTests {
  @Test func retireStagingOnlyAfterReceipt() async throws {
    defer { clean() }
    _ = try partiallyUploaded(UUID())
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(a)
    let shown = try #require(a.guestOffer)
    try await a.decideGuests(add: true, offer: shown)
    let root = try homes.root(for: keeper.session)
    let added = try #require(try CaptureInventory.list(at: root, forPlaces: true).first)
    let staged = added.uploadDirectory.appendingPathComponent("Previous/capture.hexcap")
    StoredScans.clear(added)
    #expect(try Data(contentsOf: staged) == Data([1, 2, 3]))
    let receipt = UUID()
    var fresh = try UploadState(name: "Example", totalBytes: 20)
    fresh.storedInCloud = true
    fresh.captureID = receipt.uuidString
    try fresh.save(to: added.uploadDirectory.appendingPathComponent("upload.json"))
    try CaptureInventory.markStored(added, as: StoredScan(captureID: receipt, bytes: 20))
    StoredScans.clear(added)
    #expect(!files.fm.fileExists(atPath: staged.path))
    #expect(files.fm.fileExists(atPath: added.directory.path))
  }
}

extension AccountTransitionTests {
  @Test func importedModelKeepsItsLocalJob() async throws {
    defer { clean() }
    let id = UUID().uuidString
    let original = try homes.root(for: nil).appendingPathComponent(id)
    let writer = try CaptureBundleWriter(directory: original, device: "Simulated")
    let frame = CaptureFrame(index: 0, timestamp: 0,
      transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
      intrinsics: [4, 0, 2, 0, 4, 1, 0, 0, 1], imageWidth: 4, imageHeight: 2,
      trackingState: "normal", exposure: .init(durationS: 0.001))
    try writer.append(frame)
    try writer.appendStill(frame, blurPixels: 1, jpeg: Data([1]))
    let manifest = try writer.finish(model: true, video: false)
    let sidecars = ScanSidecars(capture: original)
    try files.fm.createDirectory(at: sidecars.directory, withIntermediateDirectories: true)
    var job = ModelJob(id: id, engine: .triangles, startedAt: manifest.startedAt, output: "model.usdz")
    job.phase = .paused
    job.progress = 0.5
    job.requested = true
    try JSONEncoder().encode(job).write(to: sidecars.job)
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(a)
    let offer = try #require(a.guestOffer)
    #expect(offer.recordings.first?.savedJob == job)
    try await a.decideGuests(add: true, offer: offer)
    let root = try homes.root(for: keeper.session)
    let added = try #require(try CaptureInventory.list(at: root).first)
    #expect(!added.quarantined && added.id != id)
    #expect(added.savedJob?.id == added.id)
    #expect(added.savedJob?.progress == 0.5 && added.savedJob?.phase == .paused)
  }
}

extension AccountTransitionTests {
  @Test func lapseDuringOfferAllowsRenewal() async throws {
    defer { clean() }
    let id = UUID()
    _ = try partiallyUploaded(id)
    let login = login("first", issuer: old, hosted: false)
    let a = app(login + admitted(files.person) + [(401, "{}")])
    try await verify(a)
    let shown = try #require(a.guestOffer)
    await a.refresh()
    guard case .lapsed = a.step else { throw AccountError.unavailable }
    #expect(a.guestOffer == nil)
    await #expect(throws: AccountError.unavailable) { try await a.decideGuests(add: true, offer: shown) }
    let renewed = app(login + admitted(files.person))
    renewed.showGuestRecordings(automatic: true)
    #expect(renewed.guestOffer == nil)
    try await verify(renewed)
    let fresh = try #require(renewed.guestOffer)
    #expect(fresh.presentation != shown.presentation && fresh.available == [id.uuidString])
    #expect(try ids(keeper.session).isEmpty)
    try await renewed.decideGuests(add: true, offer: fresh)
    #expect(try ids(keeper.session).count == 1)
  }

  @Test func finishedMoveClosesGuestList() async throws {
    defer { clean() }
    _ = try partiallyUploaded(UUID())
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(a)
    let shown = try #require(a.guestOffer)
    let session = try #require(keeper.session)
    // Recover on the same screen after a write was interrupted.
    #expect(throws: CancellationError.self) {
      try homes.decide(shown, add: true, session: session) { throw CancellationError() }
    }
    a.showGuestRecordings(automatic: false)
    #expect(a.guestOffer == nil && !a.hasGuestRecordings)
    #expect(try ids(session).count == 1)
    #expect(try ids(nil).isEmpty)
  }
}
