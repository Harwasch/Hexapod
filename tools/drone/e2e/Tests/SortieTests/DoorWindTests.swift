#if SORTIE_DOOR_WIND
import DroneKit
import Testing
@testable import DroneSimulated
@testable import Compare

@Test func doorWindRequiresMotionAtTheRequestedPhase() async {
  let world = SimulatedWorld(home: 1, seed: 1)
  let drone = SimulatedDrone(world: world, clock: .virtual)
  let packet = await drone.state().telemetry
  func state(_ i: Int, _ flight: Telemetry.Flight, _ v: SIMD3<Double>, _ yaw: Double) -> SimulationState {
    let q = SimulatedWorld.pose(at: [0, 1, 0], yaw: yaw)
    let e = Exposure(time: Double(i) / 20, body: q, camera: q, velocity: v, world: world)
    return SimulationState(now: e.time, truth: e, video: nil, telemetry: packet, connected: true,
      contact: false, minimumClearance: 1, flight: flight, faults: [])
  }
  for phase in ["climb", "hover", "step10", "step20", "step30", "turn", "descent", "landing"] {
    let spec = DoorWind.Spec(phase: phase, speed: 12, rise: 2, seed: 1)
    let moving = DoorWind(spec), refused = DoorWind(spec)
    let when = phase == "climb" ? 10 : phase == "hover" ? 80 : phase == "landing" ? 151 : 110
    var starts = [Int]()
    for i in 0...155 {
      let flight: Telemetry.Flight = i < 50 ? .takingOff : i <= 150 ? .flying : .landing
      let previous = state(i, flight, .zero, 0)
      let wish = refused.request(i, previous, launch: 0)
      var v = wish.velocity
      if i < 50 { v.y = 0.5 }
      let yaw = Double(max(0, i - 90)) / 50 * (phase == "turn" ? 1 : 0)
      _ = moving.request(i, state(i, flight, v, yaw), launch: 0)
      if moving.start { starts.append(i) }
    }
    #expect(starts == [when])
    if phase != "hover" && phase != "landing" {
      #expect(refused.triggered == nil)
    }
  }
}

@Test func doorWindRisesLinearlyThenPersists() {
  for rise in [0.0, 0.5, 2.0] {
    for speed in [0.06, 0.09, 0.12] {
      let first = SimulatedDrone.doorRate(elapsed: 0, speed: speed, rise: rise)
      #expect(first == (rise == 0 ? speed : 0))
      let middle = SimulatedDrone.doorRate(elapsed: rise / 2, speed: speed, rise: rise)
      #expect(middle == (rise == 0 ? speed : speed / 2))
      #expect(SimulatedDrone.doorRate(elapsed: rise + 10, speed: speed, rise: rise) == speed)
    }
  }
}
#endif
