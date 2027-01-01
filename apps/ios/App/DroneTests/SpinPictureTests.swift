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

@Test func guardWidthNeedsBothEdgesEvenWithAProfile() throws {
  var profile = testProfile
  profile.halfExtents = DroneProfile.neo2HalfExtents
  #expect(profile.outlineWidth == nil)
  profile.outlineWidth = DroneProfile.neo2Width
  profile.outlineTolerance = 0.001
  var d = try floorFrame(time: 1, shift: 0, reportedX: 0, range: 0.75).depth
  d.camera.position.y = 0.75
  d.relativeError = 0.001
  // A 171 mm guard with both sides and their adjacent floor visible.
  for y in 42...54 {
    for x in 52...75 { d.metres[y * d.width + x] = 0.71 }
  }
  let pad = Pose(position: [0, profile.halfExtents.y, 0], rotation: testPose.rotation)
  #expect(SpinPictures.outline(d, launch: pad, profile: profile) != nil)
  for (x, value) in [(52, Float.nan), (63, 0.60), (75, 0.68)] {
    var hidden = d
    hidden.metres[46 * d.width + x] = value
    #expect(SpinPictures.outline(hidden, launch: pad, profile: profile) == nil)
  }
}

@Test func translatedPicturesReturnDepthButDoNotCertifyScale() throws {
  var capture = SpinCapture(origin: 0)
  for i in 0...4 {
    let x = Double(i) * 0.1
    let f = CaptureFrame(
      index: i, timestamp: Double(i) * 0.5,
      transform: [1, 0, 0, x, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1],
      intrinsics: [264, 0, 240, 0, 264, 135, 0, 0, 1], imageWidth: 480, imageHeight: 270,
      trackingState: "normal", depth: nil)
    var pixels = [UInt8]()
    for j in 0..<(480 * 270) {
      let u = (j % 480 + i * 12) / 3
      var n = UInt32((j / 480 / 3) * 1024 + u)
      n = (n ^ (n >> 7)) &* 0x9e37_79b9
      n = (n ^ (n >> 16)) &* 0x85eb_ca6b
      pixels.append(UInt8(n >> 24))
    }
    try capture.append(f, luma: pixels)
  }
  var frames = SpinPictures.measure(capture.frames)
  let tap = try #require(frames.last)
  frames.removeLast()
  let z = tap.depth.metres.filter { $0 > 0 }.sorted()
  #expect(z.count >= 16)
  if !z.isEmpty { #expect(abs(z[z.count / 2] - 2.2) < 0.1) }
  let checked = SpinPictures.registered(
    frames, placement: tap, launch: testPose, profile: testProfile)
  #expect(checked.allSatisfy { $0.depth.positionBound == nil })
}
