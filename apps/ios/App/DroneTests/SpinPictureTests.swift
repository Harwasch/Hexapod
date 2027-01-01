import Capture
import DroneKit
import Foundation
import Testing

@testable import DroneSupport

@Test func stationaryTurnCannotManufactureDepth() throws {
  var spin = SpinCapture(origin: 0)
  for n in 0..<4 {
    let frame = CaptureFrame(
      index: n, timestamp: Double(n), transform: [1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1],
      intrinsics: [60, 0, 48, 0, 60, 27, 0, 0, 1], imageWidth: 96, imageHeight: 54,
      trackingState: "normal", depth: nil)
    try spin.append(frame, luma: Array(repeating: 140, count: 96 * 54))
  }
  let frames = SpinPictures.measure(spin.frames)
  #expect(frames.count == 4)
  #expect(
    frames.allSatisfy {
      $0.depth.positionBound == nil && !$0.depth.metres.contains(where: { $0 > 0 })
    })
  #expect(throws: CaptureError.self) { try spin.prepare(mesh: nil) }
}

@Test func scaleFailsClosedOnOcclusionAndWrongProfile() {
  var model = testProfile
  model.outlineWidth = 0.2
  model.outlineTolerance = 0.001
  for obstruction in ["chair", "hand", "grass"] {
    var samples = Array(repeating: 0.2, count: 9)
    samples[obstruction.count] = .nan
    #expect(SpinPictures.scale(profile: model, widths: samples, error: 0.001) == nil)
  }
  let complete = Array(repeating: 0.2, count: 9)
  #expect(SpinPictures.scale(profile: model, widths: complete, error: 0.001) != nil)
  model.outlineWidth = 0.171
  #expect(SpinPictures.scale(profile: model, widths: complete, error: 0.001) == nil)
  model.outlineWidth = nil
  #expect(SpinPictures.scale(profile: model, widths: complete, error: 0.001) == nil)
}

@Test func stereoConflictVetoesEvenAConfidentLongReturn() throws {
  var key = try floorFrame(time: 1, shift: 0, reportedX: 0)
  var nearer = key.depth
  nearer.metres[10] = 0.5
  SpinPictures.check(&key.depth, against: nearer)
  #expect(key.depth.metres[10].isNaN)
  #expect(!key.depth.warnings.isEmpty)
}
