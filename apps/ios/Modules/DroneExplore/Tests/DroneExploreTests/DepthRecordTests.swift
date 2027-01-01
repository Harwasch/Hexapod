#if os(Linux)
import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func simulatedDepthReplayKeepsTheWholeMeasurement() throws {
  var d = DepthView(
    time: 41.62, width: 3, height: 1, metres: [0, 1.65, 0], lens: SimulatedWorld.lens,
    camera: SimulatedWorld.pose(at: [0.2, 1.1, 0], yaw: 0.4), relativeError: 0.11)
  d.positionBound = 0.083
  d.texture = 0.76
  let data = try JSONEncoder().encode(DepthRecord(d))
  let decoded = try JSONDecoder().decode(DepthRecord.self, from: data)
  #expect(decoded.view == d)
}
#endif
