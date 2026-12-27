import Foundation
import Networking
import Testing

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

@testable import Upload

// Play a callback for the current attempt unless a test explicitly supplies an older one.
extension BundleUploader {
  func sent(part: Int, bytes: Int64) {
    sent(description: snapshot.taskDescription(for: part), bytes: bytes)
  }

  func completed(part: Int, status: Int, etag: String?, error: (any Error)? = nil, response: Data? = nil) async {
    await completed(description: snapshot.taskDescription(for: part), status: status, etag: etag,
      error: error, response: response)
  }
}

// MARK: - Ledger and window state

@Test func aMissingPartIsLostOnlyAfterItStaysMissing() {
  let start = Date(timeIntervalSince1970: 1_000)
  var ledger = PartLedger()
  for part in [1, 2, 3] { ledger.submitted(part) }
  // The daemon dropped 2 and 3 from its list; their callbacks may still be on the way.
  #expect(ledger.reconcile(active: [1], now: start).isEmpty)
  #expect(ledger.outstanding == [1, 2, 3])
  #expect(ledger.reconcile(active: [1], now: start + PartLedger.lostAfter - 1).isEmpty)
  ledger.finished(3)
  #expect(ledger.reconcile(active: [1], now: start + PartLedger.lostAfter) == [2])
  #expect(ledger.outstanding == [1])
  // A part that reappears restarts its clock; an unknown running task is waited for.
  #expect(ledger.reconcile(active: [4], now: start + 2 * PartLedger.lostAfter).isEmpty)
  #expect(ledger.outstanding == [1, 4])
  #expect(ledger.reconcile(active: [1, 4], now: start + 3 * PartLedger.lostAfter).isEmpty)
  #expect(ledger.reconcile(active: [4], now: start + 3 * PartLedger.lostAfter + 1).isEmpty)
  #expect(ledger.reconcile(active: [4], now: start + 4 * PartLedger.lostAfter + 1) == [1])
  let revision = ledger.revision
  ledger.clear()
  #expect(ledger.idle && ledger.revision > revision)
}

@Test func onlyPartsCloseToExpiryAreStale() {
  let now = Date(timeIntervalSince1970: 50_000)
  let signed = [1: now + PartLedger.refreshMargin - 1, 2: now + PartLedger.refreshMargin, 3: now - 10]
  #expect(PartLedger.stale([1, 2, 3, 4], signedUntil: signed, now: now) == [1, 3])
  #expect(!PartLedger.overdue(since: now, now: now + PartLedger.lostAfter - 1))
  #expect(PartLedger.overdue(since: now, now: now + PartLedger.lostAfter))
  #expect(PartLedger.stageLimit == 8)
}

@Test func laterWindowsSkipPartsAlreadyStartedAndExpiryClearsOnAcknowledgement() throws {
  var state = try UploadState(name: "Office", totalBytes: 86 * 8 * 1024 * 1024 - 5)
  state.partSize = 8 * 1024 * 1024
  try state.acknowledge(part: 2, etag: "two")
  #expect(try state.nextWindow() == [1] + Array(3...9))
  let first = Set(try state.nextWindow())
  #expect(try state.nextWindow(excluding: first) == [])
  #expect(try state.nextWindow(excluding: first.subtracting([1])) == [1])
  #expect(try state.nextWindow(excluding: Set(1...86)) == [])

  let until = Date(timeIntervalSince1970: 7_200)
  state.signed([1, 3], until: until)
  let restored = try JSONDecoder().decode(UploadState.self, from: JSONEncoder().encode(state))
  #expect(restored.signedUntil == [1: until, 3: until])
  try state.acknowledge(part: 1, etag: "one")
  try state.acknowledge(part: 3, etag: "three")
  #expect(state.signedUntil == nil)
  state.signed([4], until: until)
  state.resumeMultipart("replacement")
  #expect(state.signedUntil == nil)
}

// MARK: - Uploader across windows, relaunch, expiry and stalls

private let mib = 5 * 1024 * 1024
private let partsTotal = 33  // Two server windows: 1...32 and 33.

private final class TestClock: @unchecked Sendable {
  private let lock = NSLock()
  private var value = Date(timeIntervalSince1970: 1_000_000)
  var now: Date { lock.withLock { value } }
  func advance(_ seconds: TimeInterval) { lock.withLock { value += seconds } }
}

/// The real API's window shape: 32 signed parts per call, each URL valid for an hour.
private actor WindowedTransport: APITransport {
  private(set) var firsts: [Int] = []
  private(set) var completes = 0
  private(set) var submittedParts: [CompletedPart] = []
  private var refused: Int?
  private var truncate: URL?
  func truncateDuringSigning(_ archive: URL) { truncate = archive }
  func refuseWindow(at first: Int) { refused = first }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = request.url!
    let json: String
    switch url.lastPathComponent {
    case "bundle-upload":
      let body = try JSONSerialization.jsonObject(with: request.httpBody!) as? [String: Any]
      #expect(body?["partSize"] as? Int == 16 << 20)
      let highWater = (firsts.max() ?? 1) - 1
      json = #"{"id":"file","status":"in_progress","partsCompleted":\#(highWater),"partsTotal":33,"uploadId":"multipart","bytes":\#(partsTotal * mib - mib + 1)}"#
    case "parts":
      if let truncate { try Data([1]).write(to: truncate) }
      let first = try JSONDecoder().decode([String: Int].self, from: request.httpBody!)["firstPartNumber"]!
      if first == refused {
        refused = nil
        return (Data(), HTTPURLResponse(url: url, statusCode: 400, httpVersion: nil, headerFields: nil)!)
      }
      firsts.append(first)
      let parts = (first...min(partsTotal, first + 31)).map {
        #"{"partNumber":\#($0),"url":"https://storage.example.test/\#($0)"}"#
      }
      json = #"{"partSize":\#(mib),"partsTotal":\#(partsTotal),"expiresIn":3600,"parts":[\#(parts.joined(separator: ","))]}"#
    case "complete":
      completes += 1
      submittedParts = try JSONDecoder().decode([String: [CompletedPart]].self, from: request.httpBody!)["parts"]!
      json = #"{"id":"file","status":"complete","bytes":\#(partsTotal * mib - mib + 1)}"#
    default:
      Issue.record("unexpected \(url.path)")
      json = "{}"
    }
    return (Data(json.utf8), HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!)
  }
}

/// A background session that never reports on its own: the test plays the daemon.
private final class DaemonParts: PartSession, @unchecked Sendable {
  private let lock = NSLock()
  private var submitted: [Int] = []
  private var running: Set<Int> = []
  private var held: Set<Int> = []
  var suspended: Set<Int> { lock.withLock { held } }
  func setSuspended(_ value: Bool) async {
    lock.withLock { held = value ? running : [] }
  }
  private var cancelRequests: [Set<Int>] = []
  var puts: [Int] { lock.withLock { submitted } }
  var cancels: [Set<Int>] { lock.withLock { cancelRequests } }
  func setActive(_ parts: Set<Int>) { lock.withLock { running = parts } }
  func activeParts() async throws -> Set<Int> { lock.withLock { running } }
  func submit(_ request: URLRequest, file: URL, description: String, suspended: Bool) {
    let part = UploadState.partNumber(description)!
    #expect(request.url?.absoluteString == "https://storage.example.test/\(part)")
    #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
    #expect(FileManager.default.fileExists(atPath: file.path))
    lock.withLock {
      submitted.append(part)
      running.insert(part)
      if suspended { held.insert(part) }
    }
  }
  func cancel(unstarted descriptions: Set<String>) async -> Set<Int> {
    let parts = Set(descriptions.compactMap(UploadState.partNumber))
    return lock.withLock {
      // Like URLSession, a cancelled task stays listed until its callback runs.
      cancelRequests.append(parts)
      return parts.intersection(running)
    }
  }
  func finish(_ part: Int) { _ = lock.withLock { running.remove(part) } }
}

private struct Rig {
  let directory: URL
  let transport = WindowedTransport()
  let parts = DaemonParts()
  let clock = TestClock()
  let base = URL(string: "https://api.example.test/api/v1")!
  var stateURL: URL { directory.appendingPathComponent("upload.json") }

  init() throws {
    directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    // Sparse: the bytes are zeros and cost no disk until a part is staged.
    let archive = directory.appendingPathComponent("capture.hexcap")
    FileManager.default.createFile(atPath: archive.path, contents: nil)
    let handle = try FileHandle(forWritingTo: archive)
    try handle.truncate(atOffset: UInt64(partsTotal * mib - mib + 1))
    try handle.close()
    var state = try UploadState(name: "Office", totalBytes: UInt64(partsTotal * mib - mib + 1))
    state.apiBase = base.absoluteString
    state.captureID = "capture"
    try state.save(to: stateURL)
  }

  /// A fresh uploader on the same folder is what a relaunch builds.
  /// `room` is how many staged bodies fit on the phone's disk.
  func uploader(room: Int = .max) async throws -> BundleUploader {
    let clock = clock
    let directory = directory
    return try await BundleUploader(
      directory: directory, apiBase: base, token: { "test-key" }, transport: transport,
      session: parts, clock: { clock.now }, willStage: { _ in
        let bodies = try FileManager.default.contentsOfDirectory(atPath: directory.path)
          .filter { $0.hasSuffix(".body") }.count
        if bodies >= room { throw CocoaError(.fileWriteOutOfSpace) }
      })
  }

  func deliver(_ uploader: BundleUploader, _ numbers: some Sequence<Int>) async {
    for part in numbers {
      parts.finish(part)
      await uploader.completed(part: part, status: 200, etag: "e\(part)")
    }
  }

  func remove() { try? FileManager.default.removeItem(at: directory) }
}

@Test func fourConnectionsRefillWithinEightBodiesAndReuseSignedLinks() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader()
  try await uploader.resume()
  #expect(PartLedger.connections == 4)
  #expect(rig.parts.puts == Array(1...8))
  #expect(try UploadState.load(from: rig.stateURL).signedUntil?.count == 8)
  for n in 1...partsTotal {
    await rig.deliver(uploader, [n])
    let bodies = try FileManager.default.contentsOfDirectory(atPath: rig.directory.path)
      .filter { $0.hasSuffix(".body") }
    #expect(!bodies.contains("part-\(n).body") && bodies.count <= 8)
    if n == 4 { #expect(rig.parts.puts == Array(1...12)) }
  }
  #expect(await rig.transport.firsts == [1, 33])
  #expect(await rig.transport.completes == 1)
  let names = try FileManager.default.contentsOfDirectory(atPath: rig.directory.path)
  #expect(!names.contains { $0.hasSuffix(".body") })
  #expect(try UploadState.load(from: rig.stateURL).uploadComplete)
}

@Test(arguments: [1, 3]) func aNearlyFullPhoneSendsTheBodiesThatFit(room: Int) async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader(room: room)
  try await uploader.resume()
  #expect(rig.parts.puts == Array(1...room))
  #expect(try UploadState.load(from: rig.stateURL).paused != true)
  for part in 1...partsTotal { await rig.deliver(uploader, [part]) }
  #expect(rig.parts.puts == Array(1...partsTotal))
  #expect(try UploadState.load(from: rig.stateURL).uploadComplete)
}

@Test func aFullPhonePausesAndSaysSo() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader(room: 0)
  await #expect(throws: CocoaError.self) { try await uploader.resume() }
  #expect(rig.parts.puts.isEmpty)
  #expect(try UploadState.load(from: rig.stateURL).pauseReason == .phoneFull)
}

@Test func aRefusedLaterWindowCanResumeWithoutReplayingConfirmedParts() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  await rig.transport.refuseWindow(at: 33)
  let uploader = try await rig.uploader()
  try await uploader.resume()
  await rig.deliver(uploader, 1...32)
  #expect(rig.parts.puts == Array(1...32))
  #expect(try UploadState.load(from: rig.stateURL).lastError != nil)
  try await uploader.resume()
  #expect(rig.parts.puts == Array(1...partsTotal))
  #expect(await rig.transport.firsts == [1, 33])
  await rig.deliver(uploader, [33])
  #expect(try UploadState.load(from: rig.stateURL).uploadComplete)
}

@Test func relaunchCancelsAndReSignsPartsWhoseURLsLapseBeforeTheyStart() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let first = try await rig.uploader()
  try await first.resume()
  await rig.deliver(first, 1...10)
  // The app is closed; iOS holds 11...16 back (a discretionary wait) for 58 minutes.
  rig.clock.advance(3600 - 2 * 60)
  let relaunched = try await rig.uploader()
  try await relaunched.resume()
  #expect(rig.parts.cancels == [Set(11...16)])
  #expect(rig.parts.puts.count == 16)
  for part in 11...16 {
    rig.parts.finish(part)
    await relaunched.completed(part: part, status: 0, etag: nil, error: URLError(.cancelled))
  }
  // Re-signed in the foreground from the first unacknowledged part, not from part 1.
  #expect(await rig.transport.firsts == [1, 11])
  #expect(Array(rig.parts.puts.dropFirst(16)) == Array(11...18))
  let fresh = try #require(try UploadState.load(from: rig.stateURL).signedUntil?[11])
  #expect(fresh == rig.clock.now + 3600)
  await rig.deliver(relaunched, 11...partsTotal)
  #expect(try UploadState.load(from: rig.stateURL).uploadComplete)
}

@Test func freshURLsAreLeftRunningOnRelaunch() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let first = try await rig.uploader()
  try await first.resume()
  rig.clock.advance(60)
  let relaunched = try await rig.uploader()
  try await relaunched.resume()
  #expect(rig.parts.cancels.allSatisfy { $0.isEmpty })
  #expect(rig.parts.puts.count == 8)
  await rig.deliver(relaunched, 1...partsTotal)
  #expect(await rig.transport.firsts == [1, 9])
  #expect(try UploadState.load(from: rig.stateURL).uploadComplete)
}

@Test func aPartLostWithoutACallbackNoLongerStallsTheUpload() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader()
  try await uploader.resume()
  // The daemon drops part 5 with no callback; every other part reports.
  let old = await uploader.snapshot.taskDescription(for: 5)
  await uploader.sent(part: 5, bytes: 1)
  rig.parts.finish(5)
  await rig.deliver(uploader, (1...32).filter { $0 != 5 })
  try await uploader.resume()  // First miss: its callback may still be coming.
  #expect(rig.parts.puts.count == 32)
  rig.clock.advance(PartLedger.lostAfter)
  // Even a stale daemon snapshot cannot trump a live byte callback.
  await uploader.sent(part: 5, bytes: Int64(mib))
  try await uploader.resume()
  #expect(rig.parts.puts.count == 32)
  rig.clock.advance(PartLedger.lostAfter)
  try await uploader.resume()
  // Before: advance() returned early on the phantom part forever.
  #expect(rig.parts.puts.suffix(2) == [5, 33] && rig.parts.puts.count == partsTotal + 1)
  #expect(await rig.transport.firsts == [1, 5])
  await rig.deliver(uploader, [33])
  #expect(await uploader.snapshot.progress == Double(31 * mib + 1) / Double(32 * mib + 1))
  // The previous attempt finally reports after the replacement has started.
  await uploader.completed(description: old, status: 200, etag: "obsolete")
  #expect((await uploader.snapshot).completed.count == partsTotal - 1)
  #expect(FileManager.default.fileExists(atPath: rig.directory.appendingPathComponent("part-5.body").path))
  await rig.deliver(uploader, [5])
  await uploader.completed(description: old, status: 200, etag: "obsolete")
  #expect((await uploader.snapshot).completed.first { $0.partNumber == 5 }?.etag == "e5")
  #expect(await rig.transport.submittedParts == (1...partsTotal).map { CompletedPart(partNumber: $0, etag: "e\($0)") })
  #expect(try UploadState.load(from: rig.stateURL).uploadComplete)
}

@Test @MainActor func anOverdueWakeDrainNoLongerStallsTheUpload() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader()
  try await uploader.resume()
  var drained = 0
  await uploader.onBackgroundEventsFinished { drained += 1 }
  await rig.deliver(uploader, 1...8)
  try await uploader.resume()
  #expect(drained == 0)
  #expect(await rig.transport.completes == 0)
  rig.clock.advance(PartLedger.lostAfter)
  try await uploader.resume()
  #expect(drained == 1)
  await rig.deliver(uploader, 9...partsTotal)
  #expect(await rig.transport.completes == 1)
  await uploader.drained()  // iOS's late drain is harmless.
  #expect(drained == 1)
}

@Test func aHoleInTheFirstWindowDoesNotOverfillTheLastWindow() throws {
  var state = try UploadState(name: "Field", totalBytes: 160 * UInt64(mib))
  state.partSize = UInt64(mib)
  try state.acknowledge(part: 2, etag: "two")
  var started = Set(1...8)
  started.remove(2)
  #expect(try state.nextWindow(excluding: started) == [9])
}

@Test func abandoningAnUploadReclaimsAllStagedBodies() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader()
  try await uploader.resume()
  await uploader.abandon()
  let names = try FileManager.default.contentsOfDirectory(atPath: rig.directory.path)
  #expect(!names.contains { $0.hasSuffix(".body") })
  #expect(names.contains("capture.hexcap") && names.contains("upload.json"))
}

@Test func aShortReadReclaimsThePartiallyWrittenBody() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader()
  await rig.transport.truncateDuringSigning(rig.directory.appendingPathComponent("capture.hexcap"))
  await #expect(throws: UploadError.self) { try await uploader.resume() }
  #expect(rig.parts.puts.isEmpty)
  let names = try FileManager.default.contentsOfDirectory(atPath: rig.directory.path)
  #expect(!names.contains { $0.hasSuffix(".body") })
}

@Test func presigningTheSecondWindowDoesNotClaimThatTheFirstWasSent() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let first = try await rig.uploader()
  try await first.resume()
  rig.parts.setActive([])  // Force-quit before any PUT finished.
  let next = try await rig.uploader()
  try await next.resume()
  let latest = await next.snapshot.taskDescription(for: 1)
  let relaunched = try await rig.uploader()
  try await relaunched.resume()
  let old = await first.snapshot.taskDescription(for: 1)
  await relaunched.completed(description: old, status: 200, etag: "wrong")
  await relaunched.completed(description: "1", status: 200, etag: "legacy")
  #expect(await relaunched.snapshot.progress == 0)
  await relaunched.completed(description: latest, status: 200, etag: "right")
  #expect(await relaunched.snapshot.completed == [CompletedPart(partNumber: 1, etag: "right")])
  #expect(rig.parts.puts == Array(1...8) + Array(1...8))
}

@Test func livePreviewHoldsExistingAndNewPUTsUntilTheLinkIsFree() async throws {
  let rig = try Rig()
  defer { rig.remove() }
  let uploader = try await rig.uploader()
  await uploader.setLivePriority(true)
  try await uploader.resume()
  #expect(rig.parts.suspended == Set(1...8))
  await uploader.setLivePriority(false)
  #expect(rig.parts.suspended.isEmpty)
  await uploader.setLivePriority(true)
  #expect(rig.parts.suspended == Set(1...8))
  // A new process has no live preview, even if the last one died mid-stream.
  let restored = try await rig.uploader()
  try await restored.resume()
  #expect(rig.parts.suspended.isEmpty)
  #expect(rig.parts.puts.count == 8)
  await restored.setLivePriority(true)
  rig.clock.advance(3600)
  await restored.setLivePriority(false)
  #expect(rig.parts.cancels == [Set(1...8)])
}
