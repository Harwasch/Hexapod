import Foundation
import Testing

@testable import AppSupport

@Test func perfMeterReportsFramesPerSecondAndMeanWorkOncePerWindow() {
  var meter = ScanPerfMeter()
  var samples: [ScanPerfMeter.Sample] = []
  // 12 Hz for three seconds, each frame taking 5 ms.
  for i in 0..<37 {
    if let sample = meter.record(time: 100 + Double(i) / 12, seconds: 0.005) { samples.append(sample) }
  }
  #expect(samples.count == 3)
  #expect(samples.allSatisfy { abs($0.fps - 12) < 1.5 && abs($0.ms - 5) < 0.01 })
  // A clock jump backwards restarts the window instead of reporting nonsense.
  #expect(meter.record(time: 50, seconds: 0.005) == nil)
  #expect(meter.record(time: .nan, seconds: 0.005) == nil)
}

@Test func fadeRefreshBudgetStaysFlatAsTheMeshGrows() {
  // Diagnosis 7.1: every cached batch re-ran its coverage fade each frame. With a budget the
  // vertices refreshed per frame stay bounded however many batches the scan holds.
  var budget = MeshBudget(limit: 32_768)
  var batches: [MeshBatch] = []
  var served = Set<MeshBatch.ID>()
  for frame in 0..<620 {
    if frame < 600 { batches += MeshBatch.batches(anchor: UUID(), vertices: 400, faces: 600) }
    let selected = budget.take(batches)
    #expect(selected.reduce(0) { $0 + $1.vertexCost } <= 32_768)
    if frame >= 600 { served.formUnion(selected.map(\.id)) }
  }
  // Rotation still reaches every batch within a few frames: 81 of 600 batches per frame.
  #expect(served.count == batches.count)
}
