import Capture
import Foundation
import Networking
import Testing
import Upload
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private let api = URL(string: "https://api.example.invalid/api/v1")!
private let raw = ["rgb.mov", "depth_00000000.f16", "frames.jsonl"]

private func temporary() -> URL {
  FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
}

/// A finished recording with everything a phone keeps beside it.
private func recording(_ base: URL, uploaded: Bool = true, captureID: UUID = UUID(),
  bytes: UInt64 = 6000) throws -> LocalCapture {
  let folder = base.appendingPathComponent("Captures/" + UUID().uuidString)
  let writer = try CaptureBundleWriter(directory: folder, device: "iPhone")
  try Data(repeating: 7, count: 2000).write(to: folder.appendingPathComponent("rgb.mov"))
  try Data(repeating: 3, count: 4096).write(to: folder.appendingPathComponent("depth_00000000.f16"))
  try writer.append(CaptureFrame(index: 0, timestamp: 0,
    transform: [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1], intrinsics: [100,0,50, 0,100,40, 0,0,1],
    imageWidth: 100, imageHeight: 80, trackingState: "normal"))
  _ = try writer.finish()
  let capture = LocalCapture(directory: folder, upload: nil)
  let sidecars = ScanSidecars(capture: folder).directory
  for directory in [sidecars, capture.uploadDirectory] {
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  }
  for name in ["mesh.ply", "poster.jpg", "coverage.jsonl", "splat.lod"] {
    try Data([1]).write(to: sidecars.appendingPathComponent(name))
  }
  try ScanVisit(sceneID: UUID(), name: "Office", quality: nil).save(folder)
  var state = try UploadState(name: "Office", totalBytes: bytes)
  state.apiBase = api.absoluteString
  state.captureID = captureID.uuidString
  state.storedInCloud = uploaded ? true : nil
  try state.save(to: capture.uploadDirectory.appendingPathComponent("upload.json"))
  for name in ["part-1.body", "archive.plist", "capture.hexcap"] {
    try Data([1]).write(to: capture.uploadDirectory.appendingPathComponent(name))
  }
  return capture
}

private func exists(_ capture: LocalCapture, _ name: String) -> Bool {
  FileManager.default.fileExists(atPath: capture.directory.appendingPathComponent(name).path)
}
private func intact(_ capture: LocalCapture) -> Bool {
  raw.allSatisfy { exists(capture, $0) } && !exists(capture, StoredScan.file)
    && FileManager.default.fileExists(atPath: capture.uploadDirectory.appendingPathComponent("part-1.body").path)
}

@MainActor private func sweep(_ base: URL, with sweep: StoredScanSweep = StoredScanSweep(),
  idle: @escaping @MainActor (LocalCapture) -> Bool = { _ in true },
  confirm: @escaping StoredScanSweep.Confirm) async {
  await sweep.run(root: base.appendingPathComponent("Captures"), api: api, idle: idle, poster: { _ in }, confirm: confirm)
}

@Test @MainActor func aStoredScanLeavesThePhoneAndKeepsItsPlace() async throws {
  let base = temporary(), id = UUID()
  defer { try? FileManager.default.removeItem(at: base) }
  let capture = try recording(base, captureID: id)
  await sweep(base) { ids in #expect(ids == [id]); return [id: 6000] }

  for name in raw { #expect(!exists(capture, name)) }
  let uploads = try FileManager.default.contentsOfDirectory(atPath: capture.uploadDirectory.path)
  #expect(uploads == ["upload.json"])
  let sidecars = ScanSidecars(capture: capture.directory).directory
  #expect(Set(try FileManager.default.contentsOfDirectory(atPath: sidecars.path))
    == ["mesh.ply", "poster.jpg", "place.json", "splat.lod"])

  // Still one healthy scan: nothing is quarantined, renamed or offered for upload.
  let rows = try CaptureInventory.list(at: base.appendingPathComponent("Captures"), forPlaces: true)
  let row = try #require(rows.first)
  #expect(rows.count == 1 && !row.quarantined && !row.interrupted && row.freed)
  #expect(!row.canTrainSplat && row.upload?.uploadComplete == true)
  let place = CaptureRow(row)
  #expect(place.placeName == "Office" && place.manifest != nil && place.visit?.sceneID != nil)
  // A second pass has nothing left to ask.
  await sweep(base) { _ in Issue.record("asked again"); return [:] }
}

@Test @MainActor func aScanTheServerDoesNotConfirmIsNeverTouched() async throws {
  let base = temporary(), id = UUID()
  defer { try? FileManager.default.removeItem(at: base) }
  let capture = try recording(base, captureID: id)
  await sweep(base) { _ in [:] }
  #expect(intact(capture))
  await sweep(base) { _ in throw URLError(.notConnectedToInternet) }
  #expect(intact(capture))
  // Another archive than the one this phone sent.
  await sweep(base) { _ in [id: 5999] }
  #expect(intact(capture))
}

@Test @MainActor func anUnfinishedUploadIsNeverOffered() async throws {
  let base = temporary()
  defer { try? FileManager.default.removeItem(at: base) }
  let paused = try recording(base, uploaded: false)
  let refining = try recording(base)
  try CloudRefineIntent.confirm(for: refining)
  let local = try recording(base)
  try FileManager.default.removeItem(at: local.uploadDirectory.appendingPathComponent("upload.json"))
  await sweep(base) { _ in Issue.record("offered"); return [:] }
  #expect(intact(paused) && intact(refining) && intact(local))
}

@Test @MainActor func aScanInUseWaitsForTheNextPass() async throws {
  let base = temporary(), id = UUID()
  defer { try? FileManager.default.removeItem(at: base) }
  let capture = try recording(base, captureID: id)
  await sweep(base, idle: { _ in false }) { _ in [id: 6000] }
  #expect(intact(capture))
  let shared = StoredScanSweep()
  shared.hold(capture.id)
  await sweep(base, with: shared) { _ in [id: 6000] }
  #expect(intact(capture))
  shared.release(capture.id)
  await sweep(base, with: shared) { _ in [id: 6000] }
  #expect(!exists(capture, "rgb.mov"))
}

@Test @MainActor func anUploadThatRestartedWhileAskingIsKept() async throws {
  let base = temporary(), id = UUID()
  defer { try? FileManager.default.removeItem(at: base) }
  let capture = try recording(base, captureID: id)
  let file = capture.uploadDirectory.appendingPathComponent("upload.json")
  await sweep(base) { _ in
    try FullArchive.require(in: file.deletingLastPathComponent())
    return [id: 6000]
  }
  #expect(raw.allSatisfy { exists(capture, $0) } && !exists(capture, StoredScan.file))
}

@Test @MainActor func aKillWhileClearingFinishesOnTheNextPass() async throws {
  let base = temporary(), id = UUID()
  defer { try? FileManager.default.removeItem(at: base) }
  let capture = try recording(base, captureID: id)
  try CaptureInventory.markStored(capture, as: StoredScan(captureID: id, bytes: 6000))
  try FileManager.default.removeItem(at: capture.directory.appendingPathComponent("rgb.mov"))
  let rows = try CaptureInventory.list(at: base.appendingPathComponent("Captures"))
  #expect(rows.count == 1 && rows[0].quarantined == false)
  await sweep(base) { _ in Issue.record("asked again"); return [:] }
  for name in raw { #expect(!exists(capture, name)) }
}

@Test @MainActor func downloadedViewsOfAStoredScanLastADay() async throws {
  let base = temporary(), id = UUID()
  defer { try? FileManager.default.removeItem(at: base) }
  let capture = try recording(base, captureID: id)
  let view = ScanSidecars(capture: capture.directory).splatCache
  // The scan is still whole here, so its views stay too.
  StoredScans.clearViews(capture, now: Date().addingTimeInterval(2 * StoredScans.viewLifetime))
  #expect(FileManager.default.fileExists(atPath: view.path))
  try CaptureInventory.markStored(capture, as: StoredScan(captureID: id, bytes: 6000))
  StoredScans.clearViews(capture)
  #expect(FileManager.default.fileExists(atPath: view.path))
  StoredScans.clearViews(capture, now: Date().addingTimeInterval(2 * StoredScans.viewLifetime))
  #expect(!FileManager.default.fileExists(atPath: view.path))
}

@Test @MainActor func aFreedScanNeverUploadsAgain() async throws {
  let base = temporary(), id = UUID()
  defer { try? FileManager.default.removeItem(at: base) }
  let capture = try recording(base, captureID: id)
  await sweep(base) { _ in [id: 6000] }
  let row = try #require(try LocalCapture.list(at: base.appendingPathComponent("Captures")).first)
  let queue = CaptureUploadQueue()
  await queue.enqueue(row, manual: true)
  #expect(queue.issues[row.id] == nil)
  // Asked for the full archive after all, it keeps its finished upload record.
  #expect(await queue.requireFullArchive(row) == false)
  #expect(FileManager.default.fileExists(atPath: capture.uploadDirectory.appendingPathComponent("upload.json").path))
}

private struct StoredServer: APITransport {
  let id: UUID
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    #expect(request.url?.path == "/api/v1/places/phone/stored" && request.httpMethod == "POST")
    #expect(request.value(forHTTPHeaderField: PhoneHistory.header) == "device-1")
    let body = try #require(try JSONSerialization.jsonObject(with: request.httpBody!) as? [String: [String]])
    #expect(body["captureIds"]?.count == 2)
    let json = #"{"captures":[{"captureId":"\#(id.uuidString.lowercased())","bytes":645087744}]}"#
    return (Data(json.utf8), HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
  }
}

@Test func theServerNamesTheScansItHolds() async throws {
  let id = UUID()
  let configuration = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"), writeToken: "k")
  let held = try await SceneHTTP.stored([id, UUID()], configuration: configuration,
    transport: StoredServer(id: id), instanceID: "device-1")
  #expect(held == [id: 645_087_744])
}
