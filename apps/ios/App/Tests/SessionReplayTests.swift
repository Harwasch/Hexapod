import Capture
import Foundation
import LiveSplat
import Testing
@testable import AppSupport

// A one-pixel diagonal step. Pooling adjacent lines before measuring turns
// this into an artificial three-pixel ramp even on a noiseless sensor.
@Test func diagonalEdgesAreSharp() throws {
  let pixels = (0..<(768 * 512)).map { i -> UInt8 in
    let phase = (i / 768 + i % 768) % 32
    return phase < 16 ? 20 : 230
  }
  let width = try #require(pixels.withUnsafeBufferPointer {
    StillGate.edgeWidth(luma: $0, width: 768, height: 512, pitch: 768)
  })
  #expect(width == 1)
  let tenBit = pixels.flatMap { [UInt8(0), $0] }
  let wide = tenBit.withUnsafeBufferPointer {
    StillGate.edgeWidth(luma: $0, width: 768, height: 512, pitch: 1536, pixelStride: 2)
  }
  #expect(wide == width)
}

private func sample(_ time: Double, x: Double = 0) -> CaptureFrame {
  CaptureFrame(index: 0, timestamp: time,
    transform: [1,0,0,x, 0,1,0,0, 0,0,1,0, 0,0,0,1],
    intrinsics: [2800,0,2016, 0,2800,1512, 0,0,1], imageWidth: 4032,
    imageHeight: 3024, trackingState: "normal", exposure: .init(durationS: 0.004, iso: 320))
}

@Test func noAcceptedStillStillLeavesARecoverableScan() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/walk")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  try writer.append(sample(0))
  #expect(throws: CaptureError.incomplete) { try writer.finish(model: true, video: false) }
  #expect(try LocalCapture.list(at: folder.deletingLastPathComponent()).map(\.id) == ["walk"])
}

@Test func stillMetadataSurvivesWithoutFinish() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let writer = try CaptureBundleWriter(directory: root, device: "Simulated")
  try writer.append(sample(0))
  try writer.appendStill(sample(0.25), blurPixels: 1, jpeg: Data([1]))
  let rows = try JSONDecoder().decode([CaptureStill].self,
    from: Data(contentsOf: root.appendingPathComponent("stills.json")))
  #expect(rows.first?.frame == sample(0.25))
}

private struct Replay {
  var survey = ModelSurvey()
  var outcomes: [ModelDiagnostics.Outcome] = []
  var saved = false, failed = false, waited = false
  var meshes: [UUID: ScanMesh] = [:]
  var frames = 0
  var upload: String?

  init(_ folder: URL) throws {
    let binary = try FileHandle(forReadingFrom: folder.appendingPathComponent("session.bin"))
    defer { try? binary.close() }
    func load(_ span: SessionSpan) throws -> Data {
      guard span.offset >= 0, (0...SessionJournal.meshLimit).contains(span.bytes) else {
        throw CaptureError.invalidFile
      }
      try binary.seek(toOffset: UInt64(span.offset))
      let data = try binary.read(upToCount: span.bytes) ?? Data()
      guard data.count == span.bytes else { throw CaptureError.incomplete }
      return data
    }
    func surfaces(_ span: SessionSpan) throws -> [ScanSurface] {
      let data = try load(span)
      guard data.count.isMultiple(of: 40) else { throw CaptureError.invalidFile }
      return data.withUnsafeBytes { raw in
        func float(_ index: Int) -> Float {
          Float(bitPattern: UInt32(littleEndian: raw.loadUnaligned(fromByteOffset: index, as: UInt32.self)))
        }
        return stride(from: 0, to: data.count, by: 40).map { i in
          ScanSurface(anchor: UUID(uuid: raw.loadUnaligned(fromByteOffset: i, as: uuid_t.self)),
            point: [float(i+16), float(i+20), float(i+24)],
            normal: [float(i+28), float(i+32), float(i+36)])
        }
      }
    }
    let decoder = JSONDecoder()
    let timeline = try Data(contentsOf: folder.appendingPathComponent("frames.jsonl"))
      .split(separator: 10).map { try decoder.decode(CaptureFrame.self, from: $0) }
    for name in ["session.jsonl", "lifecycle.jsonl"] {
      let url = folder.appendingPathComponent(name)
      if name == "lifecycle.jsonl", !FileManager.default.fileExists(atPath: url.path) { continue }
      for line in try Data(contentsOf: url).split(separator: 10) {
        let row = try decoder.decode(SessionRecord.self, from: line)
        guard row.version == 1 else { throw CaptureError.unsupported }
        switch row.event {
        case .frame(let index, _):
          let frame = try #require(timeline.indices.contains(index) ? timeline[index] : nil)
          #expect(frame.index == index)
          #expect(MeshPose(frame: frame) != nil)
          for depth in [frame.depth, frame.smoothedDepth].compactMap({ $0 }) {
            try #require(CaptureBundleWriter.safeName(depth.file))
            try #require(CaptureBundleWriter.safeName(depth.confidence))
            let z = try DepthCodec.metres(Data(contentsOf: folder.appendingPathComponent(depth.file)),
              width: depth.width, height: depth.height, name: depth.file)
            let c = try DepthCodec.mask(Data(contentsOf: folder.appendingPathComponent(depth.confidence)),
              width: depth.width, height: depth.height, name: depth.confidence)
            #expect(z.count == c.count)
          }
          frames += 1
        case .anchors(_, let changed, let removed):
          survey.update(changed, removed: removed)
          for id in removed { meshes[id] = nil }
        case .mesh(_, let id, let span):
          meshes[id] = try ScanMesh(data: load(span))
        case .request(let request, let cells, let prediction, let span):
          #expect(prediction == request.prediction)
          let hits = try surfaces(#require(span))
          #expect(survey.nominate(request, surfaces: hits) == cells)
        case .result(let expected):
          try #require(survey.pending)
          let decision = survey.evaluate(expected.frame, edge: expected.edgePixels)
          let result = survey.complete(decision, frame: expected.frame, edge: expected.edgePixels,
            written: expected.outcome != .writer)
          #expect(result.outcome == expected.outcome)
          #expect(result.gained == expected.gained)
          outcomes.append(result.outcome)
        case .finish:
          survey.finish()
          waited = !survey.canSeal
        case .saving: #expect(survey.canSeal)
        case .saved:
          #expect(survey.canSeal)
          #expect(FileManager.default.fileExists(atPath: folder.appendingPathComponent("manifest.json").path))
          saved = true
        case .error(let stage, _): failed = stage == "finish" || failed
        case .upload(let phase): upload = phase
        case .limit: throw CaptureError.incomplete
        default: break
        }
      }
    }
  }
}

// Optional local replay of an unpacked, synthetic recording.
@Test func replaySessionDirectory() throws {
  guard let path = ProcessInfo.processInfo.environment["HEX_REPLAY_DIRECTORY"] else { return }
  let report = try Replay(URL(fileURLWithPath: path))
  print("Frames", report.frames, "results", report.outcomes, "cells", report.survey.coverage.cells.count,
    "saved", report.saved, "failed", report.failed)
}

private enum Walk: CaseIterable { case room, correction, blurBurst, pending, writeFailure }

@Test(arguments: Walk.allCases)
private func replayWalk(_ walk: Walk) throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/room")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  journal.record(.meshEnabled(true))
  let id = UUID()
  var pose = MeshPose(origin: [0,0,-1.22])
  journal.record(.anchors(time: 0, changed: [id: pose], removed: []))
  let points = (0..<12).map { i in
    SIMD3<Float>(Float(i % 6) * 0.1 - 0.28, i < 6 ? 0.02 : 0.14, 0)
  }
  var faces: [ScanMesh.Face] = []
  for i: UInt32 in 0..<5 {
    faces.append(.init([i, i+1, i+6], classification: 1))
    faces.append(.init([i+1, i+7, i+6], classification: 1))
  }
  let surfaces = points.map { ScanSurface(anchor: id, point: $0, normal: [0,0,1]) }
  journal.snapshot(time: 0, anchor: id, mesh: ScanMesh(vertices: points, faces: faces))
  let blurred = walk == .blurBurst
  let positions: [Double] = walk == .room || blurred ? [0, -0.3, 0.33] : [0]
  for (i, x) in positions.enumerated() {
    let time = Double(i) * 1.1
    var frame = sample(time, x: x)
    frame.index = i
    let depth = DepthReference(file: "depth_\(i).f16", confidence: "depth_\(i).u8", width: 1, height: 1)
    frame.depth = depth
    let metres = Float16(1.22).bitPattern.littleEndian
    try withUnsafeBytes(of: metres) { try Data($0).write(to: folder.appendingPathComponent(depth.file)) }
    try Data([2]).write(to: folder.appendingPathComponent(depth.confidence))
    try writer.append(frame)
    journal.record(.frame(index: i, time: time))
    journal.request(StillRequest(time: time, manual: false, origin: [Float(x),0,0], focal: 2800,
      gyro: 0.03, speed: 0.2, distance: 1.22, shutter: 0.004), cells: 8, surfaces: surfaces)
    if walk == .pending { journal.record(.finish) }
    var still = sample(time + 0.15, x: x)
    still.index = blurred ? 0 : i
    let ok = !blurred && walk != .writeFailure
    if ok { try writer.appendStill(still, blurPixels: 1, jpeg: Data([1])) }
    journal.record(.result(StillResult(frame: still, edgePixels: blurred ? 4 : 1,
      outcome: ok ? .accepted : blurred ? .blur : .writer, gained: ok ? points.count : 0)))
  }
  let old = pose.position(points[5])
  if walk == .correction {
    pose.origin.y += 0.22
    journal.record(.anchors(time: 1, changed: [id: pose], removed: []))
  }
  if walk != .pending { journal.record(.finish) }
  do {
    try journal.publish(writer, model: true, video: false,
      failure: walk == .writeFailure ? CaptureError.recordingFailed : nil)
    SessionJournal.note(.upload("queued"), in: folder)
  } catch {
    #expect(ModelDiagnostics.reason(error) == (blurred ? "incomplete" : "recordingFailed"))
    SessionJournal.note(.error(stage: "finish", code: ModelDiagnostics.reason(error)), in: folder)
  }
  let replay = try Replay(folder)
  #expect(try LocalCapture.list(at: folder.deletingLastPathComponent()).map(\.id) == ["room"])
  #expect(replay.frames == positions.count)
  #expect(replay.meshes[id]?.vertices == points)
  #expect(replay.waited == (walk == .pending))
  let failed = blurred || walk == .writeFailure
  #expect(replay.failed == failed)
  #expect(replay.saved == !failed)
  #expect(replay.upload == (failed ? nil : "queued"))
  let map = replay.survey.coverage
  let credit = replay.survey.visibleCredit(surfaces + surfaces)
  #expect(credit == (failed ? 0 : walk == .room ? 1 : 0.5))
  let fade = map.modelFade(at: pose.position(points[5]))
  #expect(fade == (failed ? 1 : walk == .room ? 0 : 0.5))
  if walk == .correction { #expect(map.modelFade(at: old) == 1) }
  if blurred { #expect(replay.outcomes == [.blur, .blur, .blur]) }
}

@Test @MainActor func interruptedCaptureRecoversLatestGeometryWithoutUpload() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/crash")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  try writer.append(sample(0))
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  let id = UUID()
  journal.record(.anchors(time: 0, changed: [id: MeshPose()], removed: []))
  journal.snapshot(time: 0, anchor: id, mesh: ScanMesh(vertices: [.zero, [1,0,0], [0,1,0]],
    faces: [.init([0,1,2], classification: 1)]))
  let pose = MeshPose(origin: [2,3,4])
  journal.record(.anchors(time: 1, changed: [id: pose], removed: []))
  let file = try FileHandle(forWritingTo: folder.appendingPathComponent("session.jsonl"))
  try file.seekToEnd()
  try file.write(contentsOf: Data("{".utf8))
  try file.close()
  RecordingDirectories.shared.begin(folder)
  let parent = folder.deletingLastPathComponent()
  #expect(try LocalCapture.list(at: parent).isEmpty)
  RecordingDirectories.shared.end(folder)
  let capture = try #require(try LocalCapture.recover(at: parent).first)
  #expect(capture.interrupted && !capture.canTrainSplat)
  #expect(capture.quarantined)
  let recovered = try ScanMesh(data: Data(contentsOf: ScanSidecars(capture: capture.directory).meshURL))
  #expect(recovered.vertices.first == pose.origin)
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  await queue.enqueue(capture)
  #expect(!queue.canDelete(capture))
  #expect(queue.states.isEmpty && queue.issues.isEmpty)
  #expect(!FileManager.default.fileExists(atPath: capture.uploadDirectory.path))
}

@Test func sessionLogIsBoundedAndReservesFinish() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  let journal = try SessionJournal(root, device: "Simulated", model: false, video: true, budget: 4096)
  for i in 0..<1000 { journal.record(.frame(index: i, time: Double(i))) }
  journal.record(.finish)
  try journal.seal()
  let log = try Data(contentsOf: root.appendingPathComponent("session.jsonl"))
  #expect(log.count <= 4096)
  let text = String(decoding: log, as: UTF8.self)
  #expect(text.contains("limit") && text.contains("finish") && text.contains("saving"))
}

@Test func rawShutterStreamsStayOutsideQualitySelection() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("scan")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  try writer.append(sample(0))
  try journal.sensor(time: 1, rejectedJPEG: Data([5,6]), width: 1, height: 1,
    depth: Data([0,60]), confidence: Data([2]))
  try writer.appendStill(sample(2), blurPixels: 1, jpeg: Data([7]))
  journal.record(.finish)
  let manifest = try journal.publish(writer, model: true, video: false)
  SessionJournal.note(.upload("queued"), in: folder)
  let archive = root.appendingPathComponent("capture.hexcap")
  try CaptureArchive.write(bundle: folder, to: archive)
  #expect(try CaptureArchive.readManifest(from: archive) == manifest)
  #expect(!manifest.files.contains { $0.path == "lifecycle.jsonl" })
  #expect(try Data(contentsOf: folder.appendingPathComponent("shutters.bin")) == Data([5,6,0,60,2]))
  let rows = try JSONDecoder().decode([CaptureStill].self,
    from: Data(contentsOf: folder.appendingPathComponent("stills.json")))
  #expect(rows.count == 1 && rows.first?.frame.timestamp == 2)
}

@Test func earlyRoomFailureCannotInvalidateTheSavedArchive() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/walk")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  try writer.append(sample(0))
  try writer.appendStill(sample(0.25), blurPixels: 1, jpeg: Data([1]))
  SessionJournal.note(.error(stage: "room", code: "invalidGrant"), in: folder)
  let manifest = try journal.publish(writer, model: true, video: false)
  #expect(!manifest.files.contains { $0.path == "lifecycle.jsonl" })
  SessionJournal.note(.upload("queued"), in: folder)
  let row = try #require(LocalCapture.list(at: folder.deletingLastPathComponent()).first)
  #expect(!row.interrupted)
  try CaptureArchive.write(bundle: folder, to: root.appendingPathComponent("scan.hexcap"))
}

@Test(arguments: ["session.bin", "shutters.bin", "diagnostic", "session.jsonl"])
func optionalReplayFailurePreservesModel(sidecar: String) throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/sample")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  if sidecar != "diagnostic" {
    try FileManager.default.createDirectory(at: folder.appendingPathComponent(sidecar),
      withIntermediateDirectories: true)
  }
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  try writer.append(sample(0))
  try writer.appendStill(sample(0.25), blurPixels: 1, jpeg: Data([1]))
  if sidecar == "diagnostic" { journal.record(.skipped(time: .nan, reason: "dropped")) }
  let manifest = try journal.publish(writer, model: true, video: false)
  #expect(!manifest.files.contains { $0.path == sidecar })
  #expect(try !LocalCapture.list(at: folder.deletingLastPathComponent())[0].interrupted)
  #expect(try ModelSamples(folder).stills.count == 1)
  try CaptureArchive.write(bundle: folder, to: root.appendingPathComponent("model.hexcap"))
  let tail = try String(contentsOf: folder.appendingPathComponent("lifecycle.jsonl"), encoding: .utf8)
  #expect(tail.contains("error"))
}

@Test func supplementaryWritesCannotPoisonAcceptedStills() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/model")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  try writer.append(sample(0))
  try writer.appendStill(sample(0.25), blurPixels: 1, jpeg: Data([1]))
  journal.optional("shutterReplay") { throw CaptureError.invalidFrame }
  journal.saveDetails(CaptureDetails(duration: .nan), bundle: writer)
  try FileManager.default.createDirectory(at: folder.appendingPathComponent("location.jsonl"),
    withIntermediateDirectories: true)
  journal.location(CaptureLocation(timestamp: 10, latitude: 45, longitude: 1, altitudeM: 10,
    horizontalAccuracyM: 1, verticalAccuracyM: 1), bundle: writer)
  let manifest = try journal.publish(writer, model: true, video: false)
  #expect(manifest.locationLog == nil && manifest.location == nil)
  #expect(!manifest.files.contains { $0.path == "capture-info.json" || $0.path == "location.jsonl" })
  var missing = Set<String>()
  try SessionJournal.read(in: folder) { record in
    if case .error(let stage, _) = record.event { missing.insert(stage) }
  }
  #expect(missing == ["shutterReplay", "capture-info.json", "location"])
  #expect(try !LocalCapture.list(at: folder.deletingLastPathComponent())[0].interrupted)
}

// Builds 41–44 inventoried lifecycle.jsonl at its Stop-time size. Every later
// append must neither quarantine the scan nor block its upload archive.
@Test func oldManifestListingLifecycleSurvivesLaterAppends() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/old")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  try writer.append(sample(0))
  try writer.appendStill(sample(0.25), blurPixels: 1, jpeg: Data([1]))
  SessionJournal.note(.error(stage: "room", code: "invalidGrant"), in: folder)
  var manifest = try journal.publish(writer, model: true, video: false)
  // Reproduce the old writer: the tail is listed with its size at Stop.
  let tail = folder.appendingPathComponent("lifecycle.jsonl")
  let size = try #require(FileManager.default.attributesOfItem(atPath: tail.path)[.size] as? NSNumber)
  manifest.files.append(BundleFile(path: "lifecycle.jsonl", bytes: size.uint64Value))
  manifest.files.sort { $0.path < $1.path }
  try JSONEncoder().encode(manifest).write(to: folder.appendingPathComponent("manifest.json"))
  SessionJournal.note(.upload("queued"), in: folder)
  SessionJournal.note(.upload("started"), in: folder)
  let rows = try LocalCapture.list(at: folder.deletingLastPathComponent())
  let row = try #require(rows.first)
  #expect(rows.count == 1 && !row.quarantined && !row.interrupted)
  #expect(FileManager.default.fileExists(atPath: folder.appendingPathComponent("manifest.json").path))
  let archive = root.appendingPathComponent("upload/capture.hexcap")
  try FileManager.default.createDirectory(at: archive.deletingLastPathComponent(), withIntermediateDirectories: true)
  try PreparedArchive.ensure(bundle: folder, archive: archive)
  let stored = try CaptureArchive.readManifest(from: archive)
  #expect(!stored.files.contains { $0.path == "lifecycle.jsonl" })
  #expect(stored.files.count == manifest.files.count - 1)
  // Idempotent: a second preparation reuses the same complete archive.
  SessionJournal.note(.upload("stored"), in: folder)
  try PreparedArchive.ensure(bundle: folder, archive: archive)
  #expect(try CaptureArchive.readManifest(from: archive) == stored)
}

// A broken replay log must never fail capture, but it must not go silent either.
@Test func journalFailureDuringFramesIsSurfacedWithoutFailingCapture() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/frames")
  let writer = try CaptureBundleWriter(directory: folder, device: "Simulated")
  try FileManager.default.createDirectory(at: folder.appendingPathComponent("session.jsonl"),
    withIntermediateDirectories: true)
  let journal = try SessionJournal(folder, device: "Simulated", model: true, video: false)
  try writer.append(sample(0))
  journal.record(.frame(index: 0, time: 0))
  journal.record(.frame(index: 1, time: 0.1))
  journal.optional("smoothedDepth") { throw CaptureError.invalidFrame }
  try writer.appendStill(sample(0.25), blurPixels: 1, jpeg: Data([1]))
  _ = try journal.publish(writer, model: true, video: false)
  let tail = try String(contentsOf: folder.appendingPathComponent("lifecycle.jsonl"), encoding: .utf8)
  let stages = tail.split(separator: "\n").compactMap { line -> String? in
    guard let row = try? JSONDecoder().decode(SessionRecord.self, from: Data(line.utf8)),
      case .error(let stage, _) = row.event else { return nil }
    return stage
  }
  #expect(stages.filter { $0 == "journal" }.count == 1)
  #expect(stages.contains("smoothedDepth"))
  #expect(try !LocalCapture.list(at: folder.deletingLastPathComponent())[0].interrupted)
}

/// Harrison 2026-12-27: the session log reads as time into the scan, not device uptime.
@Test func journalRowsCountSecondsSinceTheScanBegan() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: root) }
  let journal = try SessionJournal(root, device: "elapsed-test", model: false, video: true)
  journal.record(.finish)
  try journal.seal()
  let rows = try Data(contentsOf: root.appendingPathComponent("session.jsonl")).split(separator: 10)
    .map { try JSONDecoder().decode(SessionRecord.self, from: Data($0)) }
  #expect(rows.count >= 2)
  for row in rows {
    #expect(row.version == 1 && row.uptime == nil)
    #expect((0..<60).contains(try #require(row.elapsed)))
  }
  // Rows from older builds still read.
  let old = try JSONDecoder().decode(SessionRecord.self,
    from: Data(#"{"version":1,"uptime":901.3,"event":{"finish":{}}}"#.utf8))
  #expect(old.uptime == 901.3 && old.elapsed == nil)
}
