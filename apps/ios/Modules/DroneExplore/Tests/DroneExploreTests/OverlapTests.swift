import DroneKit
import DroneSimulated
import Foundation
import Testing
@testable import DroneExplore

func trackingFixture(at p: Point) -> LandmarkField {
  var field = LandmarkField()
  for i in 0..<8 {
    for j in 0..<6 {
      let a = (Double(i) - 3.5) / 8 / SimulatedWorld.lens.fx
      let b = (Double(j) - 2.5) / 6 / SimulatedWorld.lens.fy
      field.add(p + 2 * Point(a, b, -1), from: p)
      field.add(p + 2 * Point(a, b, 1), from: p)
    }
  }
  return field
}

@Test func twoTexturedWallsAreNotTheSameLandmarks() throws {
  let lens = SimulatedWorld.lens
  let origin = Point(0, 1.3, 0)
  let field = trackingFixture(at: origin)
  let policy = try #require(TrackerOverlap(minimumShare: 0.7))
  let reference = TrackedView(position: origin, yaw: 0, pitch: 0)
  func accepts(_ yaw: Double, _ distance: Double) -> Bool {
    let next = TrackedView(position: origin + Point(distance, 0, 0), yaw: yaw, pitch: 0)
    return policy.keeps(reference, next, field: field, lens: lens)
  }
  #expect(accepts(0.05, 0.1))
  #expect(field.visible(from: origin, yaw: .pi, pitch: 0, lens: lens).established)
  #expect(!accepts(.pi, 0))
  #expect(!accepts(0, 2.9))
  #expect(!accepts(.nan, 0))
  #expect(TrackerOverlap(minimumShare: .nan) == nil)
  #expect(TrackerOverlap(minimumShare: 0) == nil)
  #expect(TrackerOverlap(minimumShare: 1.1) == nil)
}
