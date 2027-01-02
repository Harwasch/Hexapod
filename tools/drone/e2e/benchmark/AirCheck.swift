import DroneKit
@testable import DroneSimulated
import Foundation

/// Open floor, stationary sticks. No flight guard or tracker in this physics check.
@main struct AirCheck {
  static func main() async throws {
    var world = SimulatedWorld(home: 1, seed: 1)
    world.boxes = Array(world.boxes.prefix(1))
    let drone = SimulatedDrone(world: world)
    _ = await drone.connect()
    try await drone.takeOff()
    var ordered = false
    for i in 1...1500 {
      let state = await drone.advance(by: 0.01)
      let p = state.truth.body.position
      let v = state.truth.velocity
      print(i, state.flight, p, v, state.truth.body.rotation, state.contact)
      if i == 600 {
        guard state.flight == .flying else { exit(2) }
        try await drone.land()
        ordered = true
      }
      if state.flight == .grounded {
        guard ordered, !state.contact else { exit(3) }
        let wanted = Trial.value("wind") * state.now
        if wanted > 0 && abs(p.x - wanted) > 0.03 * wanted {
          FileHandle.standardError.write(Data("Expected \\(wanted) m at \\(state.now) s, got \\(p.x) m\n".utf8))
          exit(1)
        }
        return
      }
    }
    exit(4)
  }
}
