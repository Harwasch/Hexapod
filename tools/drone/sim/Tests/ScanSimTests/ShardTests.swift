import Foundation
import Testing

@testable import ScanSim

@Test func shardAuditRejectsMissesOverlapsAndMissingBatteries() throws {
  let files = FileManager.default
  let folder = files.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? files.removeItem(at: folder) }
  let shard = folder.appendingPathComponent("outdoor-1-1")
  try files.createDirectory(at: shard, withIntermediateDirectories: true)
  let args = ["ScanSim", "--summary", "outdoor", "1", "1", folder.path, "2"]
  func record(_ battery: Int, score: Double, contact: Bool = false, home: Double = 0) -> Result {
    Result(
      tracker: "fit 1", planner: "landmarks",
      home: 8, seed: 1, fault: "none", contact: contact, minimumClearance: 0.8,
      coverage: score, reachableM2: 7260, landed: true, duration: 300, landingError: home,
      coarse: score, close: 0, planM2: 7260, facesAtFiveMetres: 0,
      meanStepMS: 1, p95StepMS: 2, maxStepMS: 3, peakRSSKiB: 2048, blockedTicks: 0,
      invisibleWireMetres: 0, maxDistance: 45, maxGPSError: 1, entered: false,
      launch: .zero, battery: battery, breakdown: Breakdown())
  }
  func audit(_ flights: [Result]) throws -> Bool {
    try JSONEncoder().encode(flights).write(
      to: shard.appendingPathComponent("results-0.json"), options: .atomic)
    return try Summary.run(args)
  }
  let first = record(1, score: 0.30)
  let last = record(2, score: 0.90)
  #expect(try audit([first, last]))
  for source in ["fit 2", "stand-in", "provisional 1", ""] {
    var bad = first
    bad.tracker = source
    #expect(try !audit([bad, last]))
  }
  #expect(try !audit([first]))
  #expect(try !audit([first, first, last]))
  #expect(try !audit([record(1, score: 0.29999), last]))
  #expect(try !audit([first, record(2, score: 0.89999)]))
  #expect(try !audit([first, record(2, score: 1, contact: true)]))
  #expect(try !audit([first, record(2, score: 1, home: 1.001)]))
}
