import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func padProjectionChecksAllCornersAtBothHeightBounds() {
  let p = Point(0, 1.5, 0)
  let lens = SimulatedWorld.lens
  let steep = SimulatedWorld.pose(at: p, yaw: 0, pitch: -1.48)
  func fits(_ camera: Pose, _ radius: Double, _ error: Double) -> Bool {
    PadView.contains(camera: camera, lens: lens, centre: .zero, radius: radius, error: error)
  }
  #expect(fits(steep, 0.55, 0.04))
  #expect(!fits(steep, 0.55, 0.30))
  #expect(!fits(steep, 0.65, 0.01))
  #expect(!fits(steep, .nan, 0.01))
  #expect(!fits(SimulatedWorld.pose(at: p, yaw: .pi / 4, pitch: -1.48), 0.55, 0.04))
  #expect(!fits(SimulatedWorld.pose(at: p, yaw: 0, pitch: PadView.pitch), 0.3, 0))
}

@Test func finalRequestSurvivesSlewButIsRevokedBelowHeightOrOnLoss() {
  var look = FinalLook()
  func step(_ t: Double, height: Double, pitch: Double, clear: Bool = true) -> Bool {
    look.ask(at: t, height: height, aligned: true, possible: clear, pitch: pitch)
  }
  #expect(!step(0, height: 1.24, pitch: -0.87))
  #expect(!step(0.1, height: 1.4, pitch: -0.87, clear: false))
  #expect(step(1, height: 1.4, pitch: -0.87))
  #expect(step(1.5, height: 1.4, pitch: -1.48))
  #expect(step(2.0, height: 1.4, pitch: -1.1))
  #expect(step(2.5, height: 1.4, pitch: -0.87))
  #expect(!step(2.6, height: 1.24, pitch: -1.48))
  #expect(!step(2.7, height: 1.4, pitch: -0.87))
  #expect(!step(4, height: .nan, pitch: -0.87))
  look = FinalLook()
  #expect(step(5, height: 1.4, pitch: -0.87))
  #expect(!step(5.51, height: 1.4, pitch: -0.87))
  #expect(!step(5.6, height: 1.4, pitch: -0.87))
}
