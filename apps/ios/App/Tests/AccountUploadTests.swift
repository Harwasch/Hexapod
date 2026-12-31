import Foundation
import Testing
import Upload
import Networking
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

struct AccountUploadTests {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)

  @Test func outageSurvivesRestart() async throws {
    defer { try? FileManager.default.removeItem(at: root) }
    let request = URLRequest(url: URL(string: "https://example.com/api/v1/captures")!)
    let server = Outage()
    let upload = AccountUploadTransport(inner: server, directory: root)
    await #expect(throws: UploadOutage.self) { try await upload.data(for: request) }
    let saved = try #require(UploadRetryBook.load(root))
    #expect(saved.unavailable == true)
    let delay = try #require(saved.nextAttempt?.timeIntervalSince(saved.started))
    #expect(delay == 60)
    #expect(saved.decide(now: saved.started + 50, manual: true) == .run)
    #expect(saved.decide(now: saved.started + 80, manual: false) == .run)
    let restarted = AccountUploadTransport(inner: server, directory: root)
    await #expect(throws: UploadOutage.self) { try await restarted.data(for: request) }
    #expect(await server.calls == 1)
  }

  @Test func unknownOutageRemainsRetryable() {
    let start = Date()
    var book = UploadRetryBook(started: start)
    for _ in 0..<15 { book.failed(UploadOutage(seconds: nil, database: false), now: start) }
    #expect(book.nextAttempt == start + UploadRetryBook.cap && book.gaveUp == nil)
    #expect(book.unavailable != true)
  }

  @Test @MainActor func cleanupOnlyAfterReceipt() throws {
    let queue = CaptureUploadQueue(fixtureAPI: nil)
    let path = root.appendingPathComponent("Captures/example")
    var state = try UploadState(name: "Test", totalBytes: 12)
    var json = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(state)) as? [String: Any])
    json["paused"] = true
    state = try JSONDecoder().decode(UploadState.self, from: JSONSerialization.data(withJSONObject: json))
    let paused = LocalCapture(directory: path, upload: state)
    #expect(queue.canDelete(paused))
    #expect(StoredScans.candidate(paused, api: root) == nil)
    try FileManager.default.createDirectory(at: path, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: root) }
    let frames = path.appendingPathComponent("frames.jsonl")
    try Data([1]).write(to: frames)
    let interrupted = LocalCapture(directory: path, upload: nil)
    #expect(queue.canDelete(interrupted))
    StoredScans.clear(interrupted)
    #expect(FileManager.default.fileExists(atPath: frames.path))
    try FileManager.default.removeItem(at: frames)
    #expect(!queue.canDelete(LocalCapture(directory: path, upload: nil)))
    state.storedInCloud = true
    #expect(queue.canDelete(LocalCapture(directory: path, upload: state)))
  }

  @Test func signOutClearsCachesAndKeepsRecordings() throws {
    defer { try? FileManager.default.removeItem(at: root) }
    let paths = ["Captures/scan", "Uploads/scan", "PhoneHistory.json", "PlaceMaps/map",
      "Exports/part.zip", ScanPreviewGeometry.folder + "/preview"]
    for path in paths {
      let url = root.appendingPathComponent(path)
      try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
      try Data([1]).write(to: url)
    }
    AccountCache.clear(base: root, cache: root)
    for (index, path) in paths.enumerated() {
      #expect(FileManager.default.fileExists(atPath: root.appendingPathComponent(path).path) == (index < 2))
    }
  }

  @Test func scopedCredentialsRejectOtherRoots() {
    let mine = root.appendingPathComponent("A/Captures")
    let other = root.appendingPathComponent("B/Captures")
    let capture = LocalCapture(directory: mine.appendingPathComponent("scan"), upload: nil)
    #expect(capture.belongs(to: mine))
    #expect(!capture.belongs(to: other))
  }
}

private actor Outage: APITransport {
  var calls = 0
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    calls += 1
    return (Data(#"{"code":"database_unavailable"}"#.utf8),
      HTTPURLResponse(url: request.url!, statusCode: 503, httpVersion: nil, headerFields: ["Retry-After": "60"])!)
  }
}

extension AccountUploadTests {
  @Test func lostCompletionReconcilesOnRestart() async throws {
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: root) }
    let api = URL(string: "https://example.com/api/v1")!
    let original = root.appendingPathComponent("capture.hexcap")
    let file = root.appendingPathComponent("upload.json")
    try Data([1, 2, 3]).write(to: original)
    var state = try UploadState(name: "Test", totalBytes: 3)
    state.apiBase = api.absoluteString
    state.captureID = "capture"
    state.fileID = "file"
    state.partSize = 5 << 20
    try state.acknowledge(part: 1, etag: "ack")
    try state.save(to: file)
    var json = try #require(JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any])
    json["multipartID"] = "one"
    try JSONSerialization.data(withJSONObject: json).write(to: file)
    let server = PhoneServer([
      (200, #"{"id":"file","bytes":3,"uploadId":"one","status":"in_progress"}"#),
      (503, #"{"code":"database_unavailable"}"#), (200, #"{"id":"file","bytes":3,"status":"complete"}"#),
    ])
    func restored() throws -> BundleUploader {
      try BundleUploader(directory: root, apiBase: api, token: { "fixture" },
        transport: AccountUploadTransport(inner: server, directory: root))
    }
    let uploader = try restored()
    await #expect(throws: UploadOutage.self) { try await uploader.resume() }
    #expect(try !UploadState.load(from: file).uploadComplete)
    #expect(try Data(contentsOf: original) == Data([1, 2, 3]))
    UploadRetryBook.clear(root)
    try await restored().resume()
    #expect(try UploadState.load(from: file).uploadComplete)
    #expect(await server.requests.map { $0.url!.lastPathComponent } == ["bundle-upload", "complete", "bundle-upload"])
  }
}

extension AccountUploadTests {
  @Test func signOutClearsOtherTeamsForThisPersonOnly() throws {
    defer { try? FileManager.default.removeItem(at: root) }
    let mine = root.appendingPathComponent(UUID().uuidString)
    let current = mine.appendingPathComponent(UUID().uuidString)
    let sibling = mine.appendingPathComponent(UUID().uuidString)
    let other = root.appendingPathComponent(UUID().uuidString).appendingPathComponent(UUID().uuidString)
    for base in [current, sibling, other] {
      try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
      try Data([1]).write(to: PhoneHistoryCache.url(in: base))
    }
    AccountCache.clear(base: current, cache: root)
    for base in [current, sibling, other] {
      #expect(FileManager.default.fileExists(atPath: PhoneHistoryCache.url(in: base).path) == (base == other))
    }
  }
}

extension AccountUploadTests {
  @Test func registrationWaitsForDurableDevice() async throws {
    let store = MemoryInstances()
    store.writable = false
    let phone = PhoneInstance(store: store)
    let server = PhoneServer([(200, "{}"), (200, "{}")])
    let transport = PhoneHistory.UploadTransport(inner: server, phone: phone)
    let api = URL(string: "https://example.com/api/v1/captures/bundles")!
    var request = URLRequest(url: api.appendingPathComponent(UUID().uuidString))
    request.httpMethod = "PUT"
    request.setValue("Bearer fixture", forHTTPHeaderField: "Authorization")
    let original = try #require(phone.id(for: api))
    await #expect(throws: (any Error).self) { try await transport.data(for: request) }
    #expect(await server.requests.isEmpty)
    store.writable = true
    _ = try await transport.data(for: request)
    let relaunched = PhoneHistory.UploadTransport(inner: server, phone: PhoneInstance(store: store))
    _ = try await relaunched.data(for: request)
    #expect(await server.requests.map { $0.value(forHTTPHeaderField: PhoneHistory.header) } == [original, original])
  }
}

extension AccountUploadTests {
  @Test func signOutDropsDownloadedViewsOnlyAfterStorage() throws {
    defer { try? FileManager.default.removeItem(at: root) }
    for stored in [false, true] {
      let directory = root.appendingPathComponent("Captures/" + UUID().uuidString)
      try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
      let sidecars = ScanSidecars(capture: directory)
      try FileManager.default.createDirectory(at: sidecars.directory, withIntermediateDirectories: true)
      try Data([1]).write(to: sidecars.splatCache)
      if stored {
        let receipt = StoredScan(captureID: UUID(), bytes: 1)
        try JSONEncoder().encode(receipt).write(to: directory.appendingPathComponent(StoredScan.file))
      }
      AccountCache.clear(base: root, cache: root)
      #expect(FileManager.default.fileExists(atPath: sidecars.splatCache.path) == !stored)
    }
  }
}

private actor SegmentBucket: APITransport {
  var uploads = 0
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    guard request.url?.host == "storage.example.com" else { throw AccountError.unavailable }
    #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
    #expect(request.value(forHTTPHeaderField: PhoneHistory.header) == nil)
    #expect(request.value(forHTTPHeaderField: "X-Organization") == nil)
    uploads += 1
    return (Data(), HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil,
      headerFields: ["ETag": "part"])!)
  }
}

extension AccountUploadTests {
  @Test func liveControlSharesTheQueueDeadline() async throws {
    defer { try? FileManager.default.removeItem(at: root) }
    let id = UUID()
    let directory = root.appendingPathComponent("Captures/" + id.uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let file = directory.appendingPathComponent("still_1.jpg")
    try Data([1]).write(to: file)
    let server = PhoneServer([
      (200, #"{"segment":{"status":"pending"},"upload":{"parts":[{"partNumber":1,"url":"https://storage.example.com/part"}]}}"#),
      (503, #"{"code":"database_unavailable"}"#),
    ])
    let state = LocalCapture(directory: directory, upload: nil).uploadDirectory
    let bucket = SegmentBucket()
    let control = AccountUploadTransport(inner: server, directory: state)
    let live = LiveSegments(bundle: directory, bundleID: id, api: URL(string: "https://example.com/api/v1")!,
      token: { "fixture" }, transport: bucket, control: control, phone: PhoneInstance(store: MemoryInstances()),
      policy: .init(batchDelay: .zero))
    await live.enqueue([file.lastPathComponent])
    for _ in 0..<200 where UploadRetryBook.load(state) == nil {
      try await Task.sleep(for: .milliseconds(10))
    }
    await live.stop()
    #expect(await server.requests.count == 2)
    #expect(await bucket.uploads == 1)
    #expect(UploadRetryBook.load(state)?.unavailable == true)
    #expect(try Data(contentsOf: file) == Data([1]))
  }
}
