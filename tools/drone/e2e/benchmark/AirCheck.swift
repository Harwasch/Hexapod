import DroneKit
@testable import DroneSimulated
import Foundation

/// Open floor, stationary sticks. No flight guard or tracker in this physics check.
@main struct AirCheck {
  static func main() async throws {
    var world = SimulatedWorld(home: 1, seed: 1)
    world.boxes = Array(world.boxes.prefix(1))
    let test = ProcessInfo.processInfo.environment["AIR_CHECK"] ?? "steady"
    if test == "climb" || test == "landing" {
      let x = test == "climb" ? 0.42 : 3.2
      world.boxes.append(SimBox([x, 0, -1], [x + 0.1, 0.7, 1], .oak, 0))
    }
    let drone = SimulatedDrone(world: world)
    _ = await drone.connect()
    try await drone.takeOff()
    var ordered = false
    var landingX = 0.0
    for i in 1...1500 {
      let state = await drone.advance(by: 0.01)
      let p = state.truth.body.position
      let v = state.truth.velocity
      print(i, state.flight, p, v, state.truth.body.rotation, state.contact)
      if i == 600 {
        guard state.flight == .flying else { exit(2) }
        try await drone.land()
        ordered = true
        landingX = p.x
      }
      if state.flight == .grounded {
        let record = await drone.residual
        guard ordered, state.contact == ["climb", "landing"].contains(test),
          record.landedOutsideConfirmedSpace == (hypot(p.x, p.z) > 1.31),
          abs(record.airborneSeconds - state.now) < 1e-8 else { exit(3) }
        if state.contact && record.contactPhase != test { exit(5) }
        if test == "hold" && p.x != landingX { exit(6) }
        if test == "legacy" && !(record.model == "legacy-flying-only" && p.x < 2) { exit(7) }
        if test == "gust" && record.gustSeconds < 2 * Trial.value("gust_duration") { exit(8) }
        if test == "delayed" && !(p.x > 2.8 && p.x < 3.3) { exit(9) }
        if test != "steady" { return }
        let wanted = Trial.value("wind") * state.now
        if wanted > 0 && abs(p.x - wanted) > 0.03 * wanted {
          FileHandle.standardError.write(Data("Expected \(wanted) m at \(state.now) s, got \(p.x) m\n".utf8))
          exit(1)
        }
        return
      }
    }
    exit(4)
  }
}
