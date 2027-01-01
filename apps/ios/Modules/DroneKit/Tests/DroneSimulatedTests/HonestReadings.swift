import Foundation
import Testing
@testable import DroneKit
@testable import DroneSimulated

// A sensor replay, independent of the decisions. Follow ten minutes of
// hover with ten minutes of smooth 20 cm/s legs. F supplies the actual
// rounding, gain, correlated bias, queues, drops and reordering.
@Test func roundedHonestLongReadings() throws {
  let full = ProcessInfo.processInfo.environment["ROUNDED_FULL"] == "1"
  let seeds = full ? 100 : 1
  let ticks = full ? 6000 : 600
  var total = 0
  for seed in 0..<seeds {
    var radio = AircraftReadings(seed: UInt64(seed),
      scene: [.room, .plainFloor, .grass][seed % 3], mode: .realistic)
    var profile = SimulatedWorld.profile
    profile.flightSeconds = 3600 // isolate the watchdog from the return reserve
    let controls = MissionControls(aircraftCeiling: 20, legalCeiling: 20, tieError: 0)
    let area = Area(AreaProposal(id: "hall", name: "Hall", source: .drawn,
      outline: [[-20,-20],[20,-20],[20,20],[-20,20]], error: 0))
    let mission = Mission(scan: [area], mayFly: [area], heightLimit: 20)
    var core = FlightGuardCore(profile: profile, controls: controls)
    let ticket = core.previewMission(mission, at: 0)
    let preview = try #require(ticket)
    let confirmed = core.confirmByPersonPress(preview, current: mission, using: controls, at: 0)
    try #require(confirmed != nil)
    var pose = PoseEstimate(time: 0, state: .locked, body: Pose(
      position: [0,-1,0], rotation: [0,0,0,1]), velocity: .zero, error: 0.025,
      confidence: 1, velocityError: 0.55)
    let hover = FlightWish(phase: .hover)
    for t in [0.0, 0.25, 0.3] {
      pose.time = t
      let d = core.step(now: t, wish: hover, pose: pose,
        telemetry: Telemetry(receivedAt: t, flight: .grounded, motorsOn: false,
          batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero),
        pictureAt: t, space: Room(), appAt: t, command: t == 0.3 ? .takeOff : .none,
        returnSeconds: 0)
      if t == 0.3 { try #require(d.action == .takeOff) }
    }
    let frequency = Double.pi / 5
    func phase(_ i: Int) -> Double { Double(max(0, i - ticks)) / 10 * frequency }
    for i in -5..<(2*ticks) {
      let now = 1 + Double(i) / 10
      let speed = 0.2 * sin(phase(i))
      let t = radio.sample(Telemetry(receivedAt: now, flight: .flying, motorsOn: true,
        batteryPercent: 90, height: 1, velocity: [0,0,-speed], attitude: .zero))
      if i < 0 { continue }
      // Camera exposure 100 ms ago. A persistent 1 cm/s visual offset
      // and millimetric registration error are inside the stated bounds.
      let theta = phase(i-1)
      pose.time = now - 0.03
      pose.velocity = [0.01,0,-0.2*sin(theta)]
      pose.body?.position = [0.002*sin(now),0,0.2*(cos(theta)-1)/frequency]
      let wish = i < ticks ? hover : FlightWish(phase: .explore, velocity: [0,0,-speed])
      let decision = core.step(now: now, wish: wish, pose: pose, telemetry: t,
        pictureAt: pose.time, space: Room(), appAt: now, returnSeconds: 0)
      if decision.reason == .stale || decision.landing {
        Issue.record("seed \(seed), tick \(i), \(decision.reason), landing \(decision.landing)")
        break
      }
      total += 1
    }
  }
  print("HONEST", seeds, "seeds", total, "paired decisions")
  #expect(total == seeds * ticks * 2)
}

private struct Room: FreeSpace {
  var ceiling: Double? { 20 }
  func speedLimit(at: V, along: V) -> Double { 0.2 }
  func landingShaft(at: V, halfExtents: V) -> LandingShaft { .blocked }
  func nearestLandingSpot(from: V, halfExtents: V) -> V? { nil }
  func freeTravel(from: V, along: V, halfExtents: V, limit: Double) -> Double { limit }
}
