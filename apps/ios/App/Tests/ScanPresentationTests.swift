import Capture
import Foundation
import Testing
@testable import AppSupport

@Test func savedPlaceShowsOneMeasuredStageAndRetainsDetails() {
  for (stage, word) in [(BuildStatus.Stage.upload, "Uploading"), (.align, "Aligning"),
    (.first, "Building"), (.final, "Building"), (.ready, "Ready")] {
    let status = BuildStatus(stage: stage, label: "Detail", fraction: 0.6, failed: false)
    #expect(status.line == PlaceStatus(word, 0.6))
    #expect(status.label == "Detail")
  }
  #expect(BuildStatus.failure("aligning").line == PlaceStatus("Failed"))
  for (label, word) in [("Paused · iPhone storage full", "Paused"), ("Waiting for network", "Waiting"),
    ("Upload paused", "Paused"), ("Preparing", "Preparing"), ("Restarting", "Restarting")] {
    let status = BuildStatus(stage: .upload, label: label, fraction: nil, failed: false)
    #expect(status.line == PlaceStatus(word))
  }
}

@Test func scanReadoutKeepsWarningsAndNeverFillsInMissingCoverage() {
  #expect(ScanReadout.coverage(0.5, measured: false) == nil)
  #expect(ScanReadout.coverage(.nan, measured: true) == nil)
  #expect(ScanReadout.coverage(0.78, measured: true) == 78)
  #expect(ScanReadout.warnings(motion: nil, trackingLost: false, hot: false,
    exposure: nil, fps: nil, remaining: nil).isEmpty)
  #expect(ScanReadout.warnings(motion: "Slow down", trackingLost: true, hot: true,
    exposure: CaptureExposure(durationS: 1.0 / 30, iso: 1600), fps: 30, remaining: 500 << 20) == ["Low storage", "Too hot", "Tracking lost", "Too dark", "Slow down"])
}

@Test func scanFootprintAccumulatesOnlyMeasuredCellsAndBoundsWork() {
  var room = ScanFootprint()
  #expect(room.projected().isEmpty)
  room.observe([.zero, .zero, SIMD3(.nan, 0, 0), SIMD3(1, 1, 1)])
  #expect(room.projected().count == 2)
  for y in 0...5 {
    room.observe((0..<500).map { SIMD3(Float($0), Float(y), 0) })
  }
  let points = room.projected()
  #expect(points.count == ScanFootprint.limit)
  #expect(points.allSatisfy { (0...1).contains($0.x) && (0...1).contains($0.y) && (0...1).contains($0.z) })
}

@Test func improveIsReachableExactlyWhenItCanReadOptions() {
  let scene = UUID()
  #expect(ScanReadout.canImprove(scene: scene, networked: true, ready: true, failed: false))
  #expect(!ScanReadout.canImprove(scene: scene, networked: true, ready: false, failed: false))
  #expect(!ScanReadout.canImprove(scene: nil, networked: true, ready: true, failed: false))
  #expect(!ScanReadout.canImprove(scene: scene, networked: false, ready: true, failed: false))
  #expect(!ScanReadout.canImprove(scene: scene, networked: true, ready: true, failed: true))
}

@Test func darknessNeedsBothMeasuredLimits() {
  func dark(_ duration: Double?, _ iso: Double?, _ fps: Int? = 30) -> Bool {
    ScanReadout.warnings(motion: nil, trackingLost: false, hot: false,
      exposure: CaptureExposure(durationS: duration, iso: iso), fps: fps, remaining: nil).contains("Too dark")
  }
  let held = ExposurePlan.plan(meteredDurationS: 1.0 / 30, meteredISO: 1600,
    minDurationS: 0.001, maxDurationS: 1, minISO: 25, maxISO: 3200)
  #expect(held.shortfallEV == 0 && dark(held.durationS, held.iso))
  #expect(dark(0.033333, 1600))
  #expect(!dark(0.032, 1600))
  #expect(!dark(1.0 / 120, 1600))
  #expect(!dark(1.0 / 30, 800))
  #expect(!dark(nil, 2000) && !dark(0.05, nil))
  #expect(!dark(.infinity, 2000) && !dark(0.04, .nan))
  #expect(!dark(0.04, 2000, 0) && !dark(0.04, 2000, nil))
  #expect(dark(1.0 / 60, 1800, 60))
}
