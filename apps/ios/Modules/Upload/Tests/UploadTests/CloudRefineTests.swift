import Foundation
import Networking
import Testing

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

@testable import Upload

private actor StoredTransport: APITransport {
  var paths: [String] = []
  var beginBody: Data?
  private var registeredBytes: UInt64 = 0
  let multipart: Bool
  init(multipart: Bool = false) { self.multipart = multipart }
  var timeouts = 0
  var rejection: (path: String?, message: String)?
  func rejectNextRequest(_ detail: String, path: String? = nil) { rejection = (path, detail) }
  func timeOutNextRequest(count: Int = 1) { timeouts = count }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = request.url!
    paths.append(url.path)
    #expect(request.value(forHTTPHeaderField: "X-Hex-Refine")
      == (url.path.hasSuffix("process-bundle") ? "1" : nil))
    #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer test-key")
    if let rejection, rejection.path == nil || rejection.path == url.lastPathComponent {
      self.rejection = nil
      let body = try JSONEncoder().encode(["detail": rejection.message])
      return (body, HTTPURLResponse(url: url, statusCode: 422, httpVersion: nil, headerFields: nil)!)
    }
    if timeouts > 0 {
      timeouts -= 1
      throw URLError(.timedOut)
    }
    let json: String
    switch url.lastPathComponent {
    case _ where url.deletingLastPathComponent().lastPathComponent == "bundles":
      #expect(request.httpMethod == "PUT")
      beginBody = request.httpBody
      json = #"{"id":"capture"}"#
    case "bundle-upload" where multipart:
      struct Registration: Decodable { let bytes: UInt64 }
      registeredBytes = try JSONDecoder().decode(Registration.self, from: request.httpBody!).bytes
      json = #"{"id":"file","status":"in_progress","uploadId":"replacement","bytes":\#(registeredBytes)}"#
    case "parts":
      let body = try JSONDecoder().decode([String: Int].self, from: request.httpBody!)
      #expect(body == ["firstPartNumber": 1, "count": 32])
      json = """
        {"partSize":5242880,"partsTotal":2,"parts":[
          {"partNumber":1,"url":"https://storage.example.test/1"},
          {"partNumber":2,"url":"https://storage.example.test/2"}]}
        """
    case "complete":
      let body = try JSONDecoder().decode([String: [CompletedPart]].self, from: request.httpBody!)
      #expect(body["parts"]?.map(\.etag) == ["one", "two"])
      json = #"{"id":"file","status":"complete","bytes":\#(registeredBytes)}"#
    case "bundle-upload":
      json = #"{"id":"file","status":"complete","bytes":3}"#
    default:
      json = #"{"id":"job"}"#
    }
    return (Data(json.utf8), HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!)
  }
}

@Test func uploadStopsAtStorageAndRefineIsExplicitAndDurable() async throws {
  let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: directory) }
  try Data([1, 2, 3]).write(to: directory.appendingPathComponent("capture.hexcap"))
  let base = URL(string: "https://api.example.test/api/v1")!
  var state = try UploadState(name: "Scan", totalBytes: 3)
  state.apiBase = base.absoluteString
  state.captureID = "capture"
  try state.save(to: directory.appendingPathComponent("upload.json"))
  let transport = StoredTransport()
  let uploader = try BundleUploader(
    directory: directory, apiBase: base, token: { "test-key" }, transport: transport)
  await #expect(throws: UploadError.self) { try await uploader.refineInCloud() }
  await transport.timeOutNextRequest(count: 1 + RetryPolicy.maximumRetries)
  await #expect(throws: URLError.self) { try await uploader.resume() }
  let interrupted = try UploadState.load(from: directory.appendingPathComponent("upload.json"))
  #expect(interrupted.lastError == nil)
  #expect(interrupted.transferLabel == "Paused · 0%")
  try await uploader.resume()
  let stored = await uploader.snapshot
  #expect(stored.uploadComplete && stored.jobID == nil && stored.paused != true)
  #expect(await transport.paths == Array(repeating: "/api/v1/captures/capture/bundle-upload", count: 2 + RetryPolicy.maximumRetries))
  let restored = try BundleUploader(
    directory: directory, apiBase: base, token: { "test-key" }, transport: transport)
  try await restored.resume()
  #expect(await transport.paths.count == 2 + RetryPolicy.maximumRetries)
  try await restored.refineInCloud()
  #expect(await transport.paths.last == "/api/v1/captures/capture/process-bundle")
  #expect(try UploadState.load(from: directory.appendingPathComponent("upload.json")).jobID == "job")
}

#if os(Linux) || os(macOS)
  @Test func uploadTestTargetDeclaresNetworkingDirectly() throws {
    let package = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Package.swift")
    let manifest = try String(contentsOf: package, encoding: .utf8)
    let target = try #require(manifest.range(
      of: #"\.testTarget\s*\(\s*name:\s*"UploadTests"\s*,\s*dependencies:\s*\[[^\]]*\]"#,
      options: .regularExpression))
    #expect(manifest[target].contains("\"Networking\""))
  }
#endif

/// Simulate the daemon finishing a batch before delivering any of its callbacks.
private final class RecordedParts: PartSession, @unchecked Sendable {
  private let lock = NSLock()
  private var submitted: [Int] = []
  private var active: Set<Int> = []
  private var cancelled = 0
  var cancels: Int { lock.withLock { cancelled } }
  func setSuspended(_ value: Bool) async {}
  func cancelAll() { lock.withLock { cancelled += 1 } }
  var puts: [Int] { lock.withLock { submitted } }
  func setActive(_ parts: Set<Int>) { lock.withLock { active = parts } }
  func activeParts() async throws -> Set<Int> { lock.withLock { active } }
  func submit(_ request: URLRequest, file: URL, description: String, suspended: Bool) {
    let part = UploadState.partNumber(description)!
    #expect(request.httpMethod == "PUT")
    #expect(request.url?.absoluteString == "https://storage.example.test/\(part)")
    #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
    #expect(file.lastPathComponent == "part-\(part).body")
    #expect(FileManager.default.fileExists(atPath: file.path))
    lock.withLock { submitted.append(part) }
  }
}

private func startBatch(
  root: URL, model: Bool, site: UUID, transport: StoredTransport, parts: RecordedParts
) async throws -> BundleUploader {
  let archive = try makeUploadArchive(root: root, model: model, payloadBytes: 5 * 1024 * 1024)
  let directory = archive.deletingLastPathComponent()
  let base = URL(string: "https://api.example.test/api/v1")!
  _ = try BundleUploader(
    directory: directory, archive: archive, siteID: site, apiBase: base, token: { "test-key" })
  let uploader = try await BundleUploader(
    directory: directory, apiBase: base, token: { "test-key" }, transport: transport, session: parts)
  try await uploader.resume()
  return uploader
}

@Test(arguments: [false, true])
func batchedBeginAnnouncesBundleVersionOnlyForModel(model: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let site = UUID()
  let transport = StoredTransport(multipart: true)
  let parts = RecordedParts()
  let uploader = try await startBatch(
    root: root, model: model, site: site, transport: transport, parts: parts)
  #expect(await uploader.snapshot.captureID == "capture")
  let body = try #require(await transport.beginBody)
  struct Start: Decodable {
    let siteId: UUID
    let metadata: [String: Int]
  }
  let start = try JSONDecoder().decode(Start.self, from: body)
  #expect(start.siteId == site)
  #expect(start.metadata == (model ? ["bundleVersion": 2] : [:]))
  #expect(parts.puts == [1, 2])
}

@Test @MainActor func backgroundWindowDrainsBeforeReSigningOnlyExpiredParts() async throws {
  let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: directory) }
  let archive = directory.appendingPathComponent("capture.hexcap")
  let stateURL = directory.appendingPathComponent("upload.json")
  let first = directory.appendingPathComponent("part-1.body")
  let second = directory.appendingPathComponent("part-2.body")
  let legacy = directory.appendingPathComponent("part.body")
  let stale = directory.appendingPathComponent("part-32.body")
  for file in [legacy, stale] { try Data([0]).write(to: file) }
  let size = 5 * 1024 * 1024
  try (Data(count: size) + Data([7])).write(to: archive)
  let base = URL(string: "https://api.example.test/api/v1")!
  var state = try UploadState(name: "Scan", totalBytes: UInt64(size + 1))
  state.apiBase = base.absoluteString
  state.captureID = "capture"
  state.record(UploadError.http(401))
  try state.save(to: stateURL)
  let transport = StoredTransport(multipart: true)
  let parts = RecordedParts()
  var started = 0
  var ended = 0
  func makeUploader() async throws -> BundleUploader {
    try await BundleUploader(
      directory: directory, apiBase: base, token: { "test-key" }, transport: transport,
      session: parts, beginBackgroundTask: {
        started += 1
        return { ended += 1 }
      })
  }

  let uploader = try await makeUploader()
  try await uploader.resume()
  #expect(try UploadState.load(from: stateURL).transferLabel == "Uploading 0%")
  #expect(parts.puts == [1, 2])
  #expect(try Data(contentsOf: second) == Data([7]))
  #expect(!FileManager.default.fileExists(atPath: legacy.path))
  #expect(!FileManager.default.fileExists(atPath: stale.path))
  #expect(started == 1 && ended == 1)

  // A foreground notification may beat the completion callbacks to the actor.
  try await uploader.resume()
  #expect(parts.puts == [1, 2])
  let restored = try await makeUploader()
  parts.setActive([1, 2])
  try Data([0]).write(to: stale)
  try await restored.resume()
  #expect(!FileManager.default.fileExists(atPath: stale.path))
  #expect(try Data(contentsOf: second) == Data([7]))
  #expect(parts.puts == [1, 2])
  parts.setActive([])
  var finished = false
  await restored.onBackgroundEventsFinished { finished = true }
  try await restored.resume()  // A simultaneous foreground must wait for the ETags.
  await restored.completed(part: 2, status: 200, etag: "two")
  #expect(!FileManager.default.fileExists(atPath: second.path))
  #expect(FileManager.default.fileExists(atPath: first.path))
  #expect(try UploadState.load(from: stateURL).completed.map(\.partNumber) == [2])
  await restored.completed(part: 1, status: 403, etag: nil)
  #expect(!FileManager.default.fileExists(atPath: first.path))
  #expect(await transport.paths.count == 2)
  #expect(!finished)
  await restored.drained()
  #expect(finished)
  #expect(started == 2 && ended == 2)
  #expect(parts.puts == [1, 2, 1])
  #expect(!FileManager.default.fileExists(atPath: second.path))
  await restored.completed(part: 1, status: 200, etag: "one")
  #expect(try UploadState.load(from: stateURL).uploadComplete)
  #expect(!FileManager.default.fileExists(atPath: first.path))
  #expect(started == 3 && ended == 3)
  #expect(await transport.paths.map { URL(fileURLWithPath: $0).lastPathComponent }
    == ["bundle-upload", "parts", "bundle-upload", "parts", "bundle-upload", "complete"])
}

@Test func permanentRejectionSurvivesALaterTransientFailureInTheSameWindow() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let parts = RecordedParts()
  let uploader = try await startBatch(
    root: root, model: true, site: UUID(), transport: StoredTransport(multipart: true), parts: parts)
  await uploader.completed(part: 1, status: 400, etag: nil)
  await uploader.completed(part: 2, status: 503, etag: nil)
  #expect(parts.puts == [1, 2])
  #expect(await uploader.snapshot.transferLabel == "Failed · Upload failed")
}

@Test func cancelledWindowRetriesOnceThenPausesUntilForeground() async throws {
  let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: directory) }
  let archive = directory.appendingPathComponent("capture.hexcap")
  let stateURL = directory.appendingPathComponent("upload.json")
  let size = 5 * 1024 * 1024
  try Data(count: size + 1).write(to: archive)
  let base = URL(string: "https://api.example.test/api/v1")!
  var state = try UploadState(name: "Scan", totalBytes: UInt64(size + 1))
  state.apiBase = base.absoluteString
  state.captureID = "capture"
  try state.save(to: stateURL)
  let transport = StoredTransport(multipart: true)
  let parts = RecordedParts()
  let uploader = try await BundleUploader(
    directory: directory, apiBase: base, token: { "test-key" }, transport: transport, session: parts)
  try await uploader.resume()
  for _ in 1...2 {
    let count = await transport.paths.count
    await uploader.completed(part: 1, status: 0, etag: nil, error: URLError(.cancelled))
    #expect(await transport.paths.count == count)
    await uploader.completed(part: 2, status: 503, etag: nil)
  }
  #expect(parts.puts == [1, 2, 1, 2])
  let failures = try diagnostics(in: directory)
  #expect(failures.count == 4)
  #expect(failures.first?.urlError == URLError.cancelled.rawValue)
  #expect(failures.last?.httpStatus == 503)
  #expect(failures.allSatisfy { $0.phase == .parts && $0.captureID == "capture" })
  #expect(try UploadState.load(from: stateURL).transferLabel == "Paused · 0%")
  try await uploader.resume()
  #expect(parts.puts == [1, 2, 1, 2, 1, 2])
  #expect(try UploadState.load(from: stateURL).transferLabel == "Uploading 0%")
  await uploader.completed(part: 1, status: 200, etag: "one")
  #expect(await transport.paths.count == 6)
  await uploader.completed(part: 2, status: 200, etag: "two")
  #expect(try UploadState.load(from: stateURL).uploadComplete)
}

private func diagnostics(in directory: URL) throws -> [UploadDiagnostics.Entry] {
  let decoder = JSONDecoder()
  decoder.dateDecodingStrategy = .iso8601
  return try Data(contentsOf: UploadDiagnostics.file(in: directory)).split(separator: 10)
    .map { try decoder.decode(UploadDiagnostics.Entry.self, from: Data($0)) }
}

@Test func diagnosticsFollowModelFromBeginThroughPartRetryAndComplete() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let archive = try makeUploadArchive(root: root, model: true, payloadBytes: 5 * 1024 * 1024)
  let directory = archive.deletingLastPathComponent()
  let base = URL(string: "https://api.example.test/api/v1")!
  _ = try BundleUploader(
    directory: directory, archive: archive, siteID: UUID(), apiBase: base, token: { "test-key" })
  let transport = StoredTransport(multipart: true)
  let parts = RecordedParts()
  let uploader = try await BundleUploader(
    directory: directory, apiBase: base, token: { "test-key" }, transport: transport, session: parts)
  await transport.rejectNextRequest("unsupported version test-key https://host/?X-Amz-Signature=private")
  await #expect(throws: UploadError.self) { try await uploader.resume() }
  try await uploader.resume()
  await uploader.completed(part: 1, status: 403, etag: nil,
    response: Data("<Error><Message>Expired</Message><RequestId>private</RequestId></Error>".utf8))
  await uploader.completed(part: 2, status: 200, etag: "two")
  var events = uploader.updates.makeAsyncIterator()
  _ = await events.next()
  #expect(await uploader.snapshot.completed.map(\.partNumber) == [2])
  #expect(parts.puts == [1, 2, 1])
  await transport.rejectNextRequest("invalid completion", path: "complete")
  await uploader.completed(part: 1, status: 200, etag: "one")
  #expect(await uploader.snapshot.lastError != nil)
  try await uploader.resume()
  #expect(await uploader.snapshot.uploadComplete)
  let log = try diagnostics(in: directory)
  #expect(log.map(\.phase) == [.begin, .parts, .complete])
  #expect(log.map(\.httpStatus) == [422, 403, 422])
  #expect(log.first?.captureID == directory.lastPathComponent)
  #expect(log.first?.detail?.hasPrefix("unsupported version") == true)
  #expect(log.last?.captureID == "capture")
  #expect(log[1].part == 1 && log[1].detail == "Expired")
  #expect(log.last?.detail == "invalid completion")
  let exported = try String(contentsOf: UploadDiagnostics.file(in: directory), encoding: .utf8)
  #expect(!exported.contains("test-key") && !exported.contains("private"))
}

@Test func backgroundByteReportsAreTransientAndNeverDoubleCountETags() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let uploader = try await startBatch(root: root, model: true, site: UUID(),
    transport: StoredTransport(multipart: true), parts: RecordedParts())
  let bytes: Int64 = 2_621_440
  await uploader.sent(part: 1, bytes: bytes)
  let snapshot = await uploader.snapshot
  #expect(snapshot.progress == Double(bytes) / Double(snapshot.totalBytes))
  #expect(snapshot.completed.isEmpty)
  await uploader.completed(part: 1, status: 200, etag: "one")
  await uploader.sent(part: 1, bytes: bytes)
  let ack = await uploader.snapshot
  #expect(ack.progress == Double(bytes * 2) / Double(ack.totalBytes))
}

@Test func registrationTimeoutResumesWithoutAnotherTap() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  try Data([1, 2, 3]).write(to: root.appendingPathComponent("capture.hexcap"))
  let base = URL(string: "https://api.example.test/api/v1")!
  var state = try UploadState(name: "Scan", totalBytes: 3)
  state.apiBase = base.absoluteString
  state.captureID = "capture"
  try state.save(to: root.appendingPathComponent("upload.json"))
  let transport = StoredTransport()
  await transport.timeOutNextRequest()
  let uploader = try BundleUploader(directory: root, apiBase: base, token: { "test-key" }, transport: transport)
  try await uploader.resume()
  #expect(await uploader.snapshot.uploadComplete)
  #expect(await transport.paths == Array(repeating: "/api/v1/captures/capture/bundle-upload", count: 2))
}

// A dead upload must stop its part PUTs so it cannot hold the link for newer scans.
@Test func abandonedUploadCancelsItsPartsAndKeepsItsState() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let transport = StoredTransport(multipart: true)
  let parts = RecordedParts()
  let uploader = try await startBatch(
    root: root, model: true, site: UUID(), transport: transport, parts: parts)
  let before = await uploader.snapshot
  await uploader.abandon()
  #expect(parts.cancels == 1)
  #expect(await uploader.snapshot.captureID == before.captureID)
}

@Test func aReplacementMultipartDoesNotInheritAcknowledgements() async throws {
  let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: directory) }
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  let base = URL(string: "https://api.example.test/api/v1")!
  let size = 5 * 1024 * 1024
  try Data(count: size + 1).write(to: directory.appendingPathComponent("capture.hexcap"))
  var state = try UploadState(name: "Scan", totalBytes: UInt64(size + 1))
  state.apiBase = base.absoluteString
  state.captureID = "capture"
  state.fileID = "file"
  state.partSize = UInt64(size)
  try state.acknowledge(part: 1, etag: "stale")
  try state.save(to: directory.appendingPathComponent("upload.json"))
  let parts = RecordedParts()
  let uploader = try await BundleUploader(directory: directory, apiBase: base, token: { "test-key" },
    transport: StoredTransport(multipart: true), session: parts)
  try await uploader.resume()
  #expect(parts.puts == [1, 2])
  let fresh = await uploader.snapshot
  #expect(fresh.bundleID == state.bundleID && fresh.completed.isEmpty)
}

@Test func lateCallbackCannotOverwriteAReplacementArchive() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let uploader = try await startBatch(
    root: root, model: true, site: UUID(), transport: StoredTransport(multipart: true), parts: RecordedParts())
  let before = await uploader.snapshot
  let directory = root.appendingPathComponent("transfer")
  await uploader.abandon()
  let state = directory.appendingPathComponent("upload.json")
  let replacement = try UploadState(bundleID: before.bundleID, name: "Full", totalBytes: before.totalBytes + 1024)
  try replacement.save(to: state)
  let body = directory.appendingPathComponent("part-1.body")
  try Data([1]).write(to: body)
  await uploader.completed(part: 1, status: 200, etag: "stale")
  #expect(try UploadState.load(from: state) == replacement)
  #expect(FileManager.default.fileExists(atPath: body.path))
}
