import Capture
import Foundation
import Testing
import Upload
@testable import AppSupport

private func library() -> URL {
  FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + "/Captures")
}

@discardableResult
private func scan(_ root: URL, journal: Data = Data(), files: Int = 1) throws -> URL {
  let folder = root.appendingPathComponent(UUID().uuidString)
  let writer = try CaptureBundleWriter(directory: folder, device: "iPhone")
  try Data([1]).write(to: folder.appendingPathComponent("rgb.mov"))
  for index in 0..<files {
    try Data([1]).write(to: folder.appendingPathComponent(String(format: "depth_%08d.f16", index)))
  }
  if !journal.isEmpty { try journal.write(to: folder.appendingPathComponent("session.jsonl")) }
  try writer.append(CaptureFrame(index: 0, timestamp: 0,
    transform: [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1], intrinsics: [100,0,50, 0,100,40, 0,0,1],
    imageWidth: 100, imageHeight: 80, trackingState: "normal"))
  _ = try writer.finish()
  return folder
}

private func journal(records: Int) throws -> Data {
  let encoder = JSONEncoder()
  return try (0..<records).reduce(into: Data()) { data, index in
    data += try encoder.encode(SessionRecord(elapsed: Double(index), event: .frame(index: index, time: Double(index)))) + [10]
  }
}

@Test func placesReadsNoRecordingAndMovesNothing() throws {
  let root = library()
  defer { try? FileManager.default.removeItem(at: root.deletingLastPathComponent()) }
  let folder = try scan(root, journal: Data("not a journal\n".utf8))
  let rows = try CaptureInventory.list(at: root, forPlaces: true)
  #expect(rows.count == 1 && !rows[0].quarantined && rows[0].directory.path == folder.path)
  // The full check still sets the damaged scan aside, and Places then says so.
  #expect(try CaptureInventory.list(at: root)[0].quarantined)
  let after = try CaptureInventory.list(at: root, forPlaces: true)
  #expect(after.count == 1 && after[0].quarantined)
}

@Test func placesOpensWhileAFullCheckRuns() async throws {
  let log = try journal(records: 20_000)
  var openedFirst = false
  // On a loaded machine the check can end before this task runs again. Places that
  // waited for the check would never open first, however often it is tried.
  for _ in 0..<10 where !openedFirst {
    let root = library()
    defer { try? FileManager.default.removeItem(at: root.deletingLastPathComponent()) }
    for _ in 0..<4 { try scan(root, journal: log) }
    let done = Mutable(false)
    let full = Task.detached { () throws -> Int in
      defer { done.set(true) }
      return try CaptureInventory.list(at: root).count
    }
    try await Task.sleep(for: .milliseconds(50))
    #expect(try CaptureInventory.list(at: root, forPlaces: true).count == 4)
    openedFirst = !done.get()
    #expect(try await full.value == 4)
  }
  #expect(openedFirst)
}

@Test func aProvedJournalIsNotReadAgainUntilItChanges() throws {
  let root = library()
  defer { try? FileManager.default.removeItem(at: root.deletingLastPathComponent()) }
  let folder = try scan(root, journal: try journal(records: 10))
  _ = try CaptureInventory.list(at: root)
  var checks = JournalChecks.load(at: root)
  #expect(checks.proved.keys.sorted() == [folder.lastPathComponent])
  // Same size, other bytes: the stamp no longer matches, so it is read and refused.
  let file = folder.appendingPathComponent("session.jsonl")
  let size = try Data(contentsOf: file).count
  try Data(repeating: 120, count: size).write(to: file)
  try FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSinceNow: 5)], ofItemAtPath: file.path)
  #expect(throws: (any Error).self) { try checks.check(LocalCapture(directory: folder, upload: nil)) }
}

@Test func aScanBeingRecordedStaysOutOfPlaces() throws {
  let root = library()
  defer { try? FileManager.default.removeItem(at: root.deletingLastPathComponent()) }
  let folder = try scan(root)
  RecordingDirectories.shared.begin(folder)
  defer { RecordingDirectories.shared.end(folder) }
  #expect(try CaptureInventory.list(at: root, forPlaces: true).isEmpty)
}

private final class Mutable<Value>: @unchecked Sendable {
  private let lock = NSLock()
  private var value: Value
  init(_ value: Value) { self.value = value }
  func set(_ next: Value) { lock.withLock { value = next } }
  func get() -> Value { lock.withLock { value } }
}
