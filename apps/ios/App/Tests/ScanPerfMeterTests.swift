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
