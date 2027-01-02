import Foundation
import Testing
@testable import DroneKit

@Test func installedOutlineAndUncertainHeading() {
  var p = testProfile
  p.halfExtents = DroneProfile.neo2HalfExtents
  let h = p.halfExtents, r = hypot(h.x, h.z)
  #expect(abs(h.x - 0.0905) < 1e-12 && abs(h.z - 0.0885) < 1e-12 && h.y == 0.032)
  // A heading nobody knows can point a corner anywhere.
  for yaw in [Double.nan, .infinity, -.infinity] {
    #expect(p.yawEnvelope(heading: yaw, uncertainty: 0).x == r)
  }
  let straight = p.yawEnvelope(heading: 0, uncertainty: 0)
  #expect(abs(straight.x - h.x) < 1e-12 && abs(straight.z - h.z) < 1e-12)
  let turned = p.yawEnvelope(heading: 0, uncertainty: 0.3)
  #expect(turned.x > h.x && turned.x <= r && turned.y == h.y)
}
