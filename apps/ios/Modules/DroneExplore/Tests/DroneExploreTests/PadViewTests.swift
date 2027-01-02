import DroneKit
import DroneSimulated
import Foundation
import Testing
@testable import DroneExplore

@Test func approachFacesThePadWithoutTurningDuringTranslation() {
  let p = Point(0, 1.26, 1.1)
  let wish = FlightWish(phase: .goHome, velocity: [0,0,-0.5])
  let yaw = PadView.approach(wish, body: SimulatedWorld.pose(at: p, yaw: 1), home: .zero)
  #expect(yaw.velocity == .zero && yaw.turn < 0 && yaw.gimbalPitch == PadView.pitch)
  let aligned = PadView.approach(wish, body: SimulatedWorld.pose(at: p, yaw: 0), home: .zero)
  #expect(aligned.velocity.z == -0.23 && aligned.turn == 0)
  #expect(abs((aligned.gimbalPitch ?? 0) * 180 / .pi + 50) < 0.01)
}
