import DroneKit
import Foundation
import Testing

@testable import DroneSupport

func sample(_ time: Double, _ flight: Telemetry.Flight = .grounded) -> Telemetry {
  Telemetry(
    receivedAt: time, flight: flight, motorsOn: flight != .grounded, batteryPercent: 90,
    height: flight == .grounded ? 0 : 1, velocity: .zero)
}
func estimate(_ time: Double) -> PoseEstimate {
  PoseEstimate(
    time: time, state: .locked, body: testPose, camera: testPose, error: 0.02, confidence: 0.9)
}
func placedFlow() -> DroneFlow {
  var f = DroneFlow()
  f.start()
  f.mapped()
  f.pair()
  f.link(.confirmOnDrone)
  f.link(.joining)
  f.link(.ready)
  f.placed()
  return f
}

@Test func evidenceBeforeFlight() {
  var f = placedFlow()
  #expect(f.slide(1, now: 1) == false)
  #expect(f.receive(sample(.nan), now: 1) == false)
  #expect(f.receive(sample(2), now: 1) == false)
  #expect(f.receive(sample(1), now: 1) == true)
  #expect(f.slide(0.93, now: 1) == false)
  #expect(f.slide(.nan, now: 1) == false)
  #expect(f.slide(1, now: 2) == false)
  #expect(f.receive(sample(2), now: 2) == true)
  #expect(f.slide(1, now: 2) == true)
  f.tracked(estimate(2), phase: .explore, now: 2)
  #expect(f.stage == .launch && f.stage.needsStop)
  f.receive(sample(2.1), now: 2.1)
  #expect(f.stage == .launch)
  f.receive(sample(2.2, .flying), now: 2.2)
  #expect(f.stage == .explore)
  #expect(f.receive(sample(2.1), now: 2.2) == false)
  f.refresh(now: 3)
  #expect(f.stage == .lost)
  f.stop()
  f.tracked(estimate(3.1), phase: .explore, now: 3.1)
  f.receive(sample(3.2, .flying), now: 3.2)
  #expect(f.stage == .stop)
  f.receive(sample(3.3, .landing), now: 3.3)
  #expect(f.stage == .land && f.stage.needsStop)
  f.receive(sample(3.4), now: 3.4)
  #expect(f.stage == .swap && !f.stage.needsStop)
  f.swap(Data([42]))
  f.pair()
  #expect(f.resume == Data([42]) && f.leg == 1 && f.stage == .searching)
}

@Test func lostLinkAndEarlyStop() {
  var f = placedFlow()
  f.receive(sample(0), now: 0)
  #expect(f.slide(1, now: 0) == true)
  f.link(.lost("offline"))
  f.receive(sample(0.1), now: 0.1)
  #expect(f.stage == .stop)
  f.copy()
  f.saved()
  #expect(f.stage.needsStop)
  f.receive(sample(8), now: 8)
  f.copy()
  f.failed()
  #expect(f.stage == .retry)
  f.copy()
  f.copied()
  f.saved()
  #expect(f.stage == .done)
}

@Test func droneIsOptIn() throws {
  let name = UUID().uuidString
  let defaults = try #require(UserDefaults(suiteName: name))
  defer { defaults.removePersistentDomain(forName: name) }
  #expect(!DroneEntry.visible(in: defaults, recording: false))
  defaults.set(true, forKey: "drone")
  #expect(DroneEntry.visible(in: defaults, recording: false))
  #expect(!DroneEntry.visible(in: defaults, recording: true))
  #if DEBUG
    #expect(DroneEntry.launch(["--drone"]))
  #else
    #expect(!DroneEntry.launch(["--drone"]))
  #endif
}

@Test func stalePrelaunchMotionCannotAdvance() {
  var flow = placedFlow()
  flow.receive(sample(1), now: 1)
  #expect(flow.slide(1, now: 1.4) == true)
  #expect(flow.receive(sample(1.3, .flying), now: 1.45) == false)
  flow.receive(sample(1.5), now: 1.5)
  #expect(flow.stage == .launch)
  flow.receive(sample(1.6, .flying), now: 1.6)
  var bad = estimate(1.6)
  bad.confidence = .nan
  flow.tracked(bad, phase: .explore, now: 1.6)
  #expect(flow.stage == .lost && flow.stage.needsStop)
}

@Test func conflictingGroundEvidenceKeepsStopVisible() {
  var f = placedFlow()
  f.receive(sample(1), now: 1)
  #expect(f.slide(1, now: 1) == true)
  f.receive(sample(1.1, .flying), now: 1.1)
  for (i, h) in [Double.nan, 1.0, 0, 0].enumerated() {
    var t = sample(2 + Double(i))
    t.height = h
    if i == 2 { t.velocity = World(1, 0, 0) }
    if i == 3 { t.velocity = nil }
    f.receive(t, now: t.receivedAt)
    #expect(f.stage.needsStop)
  }
  f.receive(sample(6), now: 6)
  #expect(f.stage == .swap)
}
