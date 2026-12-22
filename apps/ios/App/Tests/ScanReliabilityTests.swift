import Capture
import Foundation
import Testing
import Upload
@testable import AppSupport

@Test func writerCauseSurvivesWithoutPrivateErrorText() {
  let codec = NSError(domain: NSOSStatusErrorDomain, code: -12909)
  let writer = NSError(domain: "AVFoundationErrorDomain", code: -11800,
    userInfo: [NSUnderlyingErrorKey: codec, NSLocalizedDescriptionKey: "private scan path"])
  #expect(ModelDiagnostics.reason(writer) == "AVFoundationErrorDomain(-11800) NSOSStatusErrorDomain(-12909)")
}

@Test func interruptionPreservesRecordingAndStopWinsOverLateResume() {
  let start = Date()
  var phase = CapturePhase.recording(start)
  #expect(phase.preservesSession)
  phase.setInterrupted(true)
  phase.setInterrupted(true)
  #expect(phase.preservesSession)
  #expect(phase.isPaused && phase.isBusy && phase.keepsScreenAwake)
  #expect(!phase.archiveFailed)
  phase.setInterrupted(false)
  #expect(phase == .recording(start))
  for end in [CapturePhase.idle, .stopping, .failed, .saved(URL(fileURLWithPath: "/scan"))] {
    phase = end
    phase.setInterrupted(true)
    phase.setInterrupted(false)
    #expect(phase == end)
    #expect(!phase.preservesSession)
    #expect(phase.archiveFailed == (end == .failed))
  }
}

@Test func archiveFailureSurvivesJournalSealAndReachesNextScanReport() throws {
  let id = UUID().uuidString
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(id)
  let folder = root.appendingPathComponent("Captures/failed")
  let defaults = try #require(UserDefaults(suiteName: id))
  defer {
    defaults.removePersistentDomain(forName: id)
    try? FileManager.default.removeItem(at: root)
  }
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  let journal = try SessionJournal(folder, device: "Simulated", model: false, video: true)
  try journal.seal()
  let original = try Data(contentsOf: folder.appendingPathComponent("session.jsonl"))
  let error = NSError(domain: "AVFoundationErrorDomain", code: -11800)
  ModelDiagnostics.failure(error, stage: "write", directory: folder, defaults: defaults)
  let tail = try Data(contentsOf: folder.appendingPathComponent("lifecycle.jsonl"))
  let record = try JSONDecoder().decode(SessionRecord.self, from: tail)
  guard case .error(let stage, let code) = record.event else {
    Issue.record("failure missing from journal")
    return
  }
  #expect(stage == "write" && code == "AVFoundationErrorDomain(-11800)")
  #expect(try Data(contentsOf: folder.appendingPathComponent("session.jsonl")) == original)
  let next = LocalCapture(directory: root.appendingPathComponent("Captures/next"), upload: nil)
  try ModelDiagnostics().export(for: next.directory, defaults: defaults)
  let data = try Data(contentsOf: UploadDiagnostics.file(in: next.uploadDirectory))
  let report = try JSONDecoder().decode(ModelDiagnostics.self, from: data)
  #expect(report.previousFailure == "write AVFoundationErrorDomain(-11800)")
}

@Test func readinessAndArchiveErrorsHaveDifferentRecoveryPaths() {
  #expect(CapturePhase.recorderFailure(ScanReadiness.waitingForDepth) == .idle)
  #expect(CapturePhase.recorderFailure(ScanReadiness.waitingForMesh) == .idle)
  #expect(CapturePhase.recorderFailure(CaptureError.incomplete).archiveFailed)
  #expect(CapturePhase.recorderFailure(ModelDiagnostics.VideoFailure.appendPixel).archiveFailed)
  #expect(ModelDiagnostics.reason(ModelDiagnostics.VideoFailure.appendPixel) == "appendPixel")
}

@Test func interruptedEmptyScanDiscardsWithJournalEvidenceOnly() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  let folder = root.appendingPathComponent("Captures/empty")
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: root) }
  let journal = try SessionJournal(folder, device: "Simulated", model: false, video: true)
  #expect(try !journal.discardInterruptedEmpty(interrupted: false, frames: 0, stills: 0))
  #expect(try !journal.discardInterruptedEmpty(interrupted: true, frames: 1, stills: 0))
  #expect(try !journal.discardInterruptedEmpty(interrupted: true, frames: 0, stills: 1))
  #expect(try journal.discardInterruptedEmpty(interrupted: true, frames: 0, stills: 0))
  let discarded = root.appendingPathComponent("DiscardedScans/empty")
  let log = try String(contentsOf: discarded.appendingPathComponent("session.jsonl"), encoding: .utf8)
  #expect(log.contains("interrupted, nothing recorded"))
  #expect(!FileManager.default.fileExists(atPath: discarded.appendingPathComponent("manifest.json").path))
  #expect(CapturePhase.recorderFailure(CaptureError.incomplete) == .failed)
  #expect(try LocalCapture.list(at: root.appendingPathComponent("Captures")).isEmpty)
}
