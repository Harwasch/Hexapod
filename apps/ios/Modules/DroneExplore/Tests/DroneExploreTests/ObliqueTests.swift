import DroneKit
import DroneSimulated
import Foundation
import Testing
@testable import DroneExplore

@Test func wallTrackingNeverAsksForADeepPitchIncludingUnshapedRequests() {
  for pitch in [-1.55, -1.3, -1.05, -0.7, 0] {
    let request = FlightWish(phase: .explore, velocity: [0.1,0,0], gimbalPitch: pitch)
    let limited = request.keepingWalls()
    #expect(limited.gimbalPitch == max(-55 * Double.pi / 180, pitch))
    #expect(limited.velocity == request.velocity && limited.phase == .explore)
  }
  #expect(FlightWish(phase: .hover, gimbalPitch: .nan).keepingWalls().gimbalPitch == nil)
  #expect(FlightWish(phase: .hover).keepingWalls().gimbalPitch == nil)
}

// Cross-sections of the unoccluded floor intersect the image trapezoid
// with the same ground sample distance limit used by Detail.observe.
// This measures potential area in one picture, never stereo credit.
@Test func priceOfObliqueFloorPictures() {
  func area(_ h: Double, _ angle: Double, _ gsd: Double) -> Double {
    let lens = SimulatedWorld.lens
    let half = atan(0.5 / lens.fy)
    let near = h / tan(angle + half)
    let far = h / tan(angle - half)
    let step = (far - near) / 4096
    var result = 0.0
    for i in 0..<4096 {
      let d = near + (Double(i) + 0.5) * step
      let image = (h * sin(angle) + d * cos(angle)) / lens.fx
      let resolution = 2 * sqrt(max(0, h * 3840 * lens.fx * gsd - h * h - d * d))
      result += min(image, resolution) * step
    }
    return result
  }
  let angle = -PassCamera.wallLimit
  let old = area(2, 1.30, 0.0025)
  let close = area(2, angle, 0.0025)
  let coarse = area(2, angle, 0.01)
  #expect(close > 0 && close < old)
  #expect(coarse > area(2, 1.30, 0.01))
  print("Planar geometry m² per picture, 2 m, no tracker credit", old, close, coarse)
}
