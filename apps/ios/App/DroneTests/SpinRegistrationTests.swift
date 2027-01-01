import Capture
import DroneKit
import Foundation
import Testing

@testable import DroneSupport

// A downward-looking camera. One pixel is 2/96 m on the floor. The right
// half of the pattern can move independently, like someone crossing the pad.
func floorFrame(
  time: Double, shift: Int, reportedX: Double, blank: Bool = false,
  moving: Bool = false, range: Float = 2
) throws -> SpinScan.Keyframe {
  let w = 128
  let h = 96
  let frame = CaptureFrame(
    index: 0, timestamp: 0,
    transform: [1, 0, 0, reportedX, 0, 0, 1, 2, 0, -1, 0, 0, 0, 0, 0, 1],
    intrinsics: [96, 0, 64, 0, 96, 48, 0, 0, 1], imageWidth: w, imageHeight: h,
    trackingState: "normal",
    depth: DepthReference(file: "depth.f32", confidence: "conf", width: w, height: h))
  var luma = [UInt8](repeating: 110, count: w * h)
  var depths = [Float](repeating: range, count: w * h)
  for i in luma.indices where !blank {
    let x = i % w + shift
    let crossing = moving && x > 72 && x < 120
    if crossing { depths[i] = 1.2 }
    var n = UInt32(256 * (i / w) + x + (crossing ? 16 : 0))
    n = (n ^ (n >> 7)) &* 0x9e37_79b9
    n = (n ^ (n >> 16)) &* 0x85eb_ca6b
    luma[i] = UInt8(n >> 24)
  }
  var capture = SpinCapture(origin: time)
  try capture.append(
    frame, luma: luma, depth: depths.withUnsafeBytes { Data($0) },
    mask: Data(repeating: 2, count: w * h), relativeError: 0.02)
  return try #require(capture.frames.first)
}

private func registered(_ frame: SpinScan.Keyframe, blank: Bool = false) throws -> DepthView {
  let reference = try floorFrame(time: 2, shift: 0, reportedX: 0, blank: blank)
  let room = try SpinRoom(mesh: testBox(), centre: frame.depth.camera.position, frames: [frame])
  let scan = try room.scan(launch: testPose, reference: reference)
  return try #require(scan.keyframes.first).depth
}

@Test func spinRejectsWrongScaleAndSlidPose() throws {
  // Pictures say half a metre. Double the baseline, or slide it sideways.
  for x in [1.0, 0.15] {
    let d = try registered(floorFrame(time: 1, shift: 24, reportedX: x))
    #expect(d.positionBound == nil)
  }
}

@Test func spinRejectsBlankWallAndMovingForeground() throws {
  let blank = try floorFrame(time: 1, shift: 24, reportedX: 0.5, blank: true)
  #expect(try registered(blank, blank: true).positionBound == nil)
  let person = try floorFrame(time: 1, shift: 24, reportedX: 0.5, moving: true)
  #expect(try registered(person).positionBound == nil)
}

@Test func spinGlassAndMirrorAreIndistinguishableFromTheBackground() throws {
  // A virtual or transmitted floor supplies exactly the same two sensor
  // streams. Even a successful pose check cannot identify the missing pane.
  let background = try floorFrame(time: 1, shift: 24, reportedX: 0.5)
  let view = try registered(background)
  let bound = try #require(view.positionBound)
  // Glass at 40 cm transmits the floor. A mirror at 60 cm reflects a
  // pattern 1.4 m from it. Both produce the identical two-metre return.
  for pane in [0.4, 0.6] {
    let measured = Double(view.metres[view.metres.count / 2])
    #expect(measured == 2)
    #expect(measured * (1 - 2 * view.relativeError) - bound > pane)
  }
}

@Test func spinMeasuresRegistrationAgainstPlacement() throws {
  let frame = try floorFrame(time: 1, shift: 24, reportedX: 0.51)
  #expect(frame.depth.positionBound == nil)
  let d = try registered(frame)
  let bound = try #require(d.positionBound)
  #expect(bound >= 0.01 && bound < 2)
  #expect(d.relativeError == frame.depth.relativeError)
}

@Test func spinNeedsIndependentMetricSupport() throws {
  let frame = try floorFrame(time: 1, shift: 24, reportedX: 0.5)
  let room = try SpinRoom(mesh: testBox(), centre: frame.depth.camera.position, frames: [frame])
  let noTap = try room.scan(launch: testPose)
  #expect(noTap.keyframes[0].depth.positionBound == nil)
  let replay = try floorFrame(time: 2, shift: 24, reportedX: 0.5)
  #expect(SpinRegistration(replay).bound(for: frame) == nil)
  let wrongRange = try floorFrame(time: 2, shift: 0, reportedX: 0, range: 1)
  #expect(SpinRegistration(wrongRange).bound(for: frame) == nil)
  var missing = try floorFrame(time: 2, shift: 0, reportedX: 0)
  missing.depth.metres = missing.depth.metres.map { _ in .nan }
  #expect(SpinRegistration(missing).bound(for: frame) == nil)
}

@Test func spinChargesRotationAndRangeUncertainty() throws {
  let frame = try floorFrame(time: 1, shift: 24, reportedX: 0.5)
  let baseline = try registered(frame)
  let original = try #require(baseline.positionBound)
  var rotated = frame
  let q = frame.depth.camera.rotation
  let half = 0.02
  rotated.depth.camera.rotation = q * cos(half) + SIMD4(q.z, q.w, -q.x, -q.y) * sin(half)
  let turned = try registered(rotated)
  let changed = try #require(turned.positionBound)
  #expect(changed > original)
  for i in [0, frame.depth.metres.count - 1] {
    let a = try #require(frame.depth.sample(i))
    let b = try #require(rotated.depth.sample(i))
    #expect(sqrt(dot(b - a, b - a)) <= changed)
  }
  var noisy = frame
  noisy.depth.relativeError *= 2
  let uncertain = try registered(noisy)
  let increased = try #require(uncertain.positionBound)
  #expect(increased > original)
}

@Test func placementGraphNeedsHeldOutOverlapAndRejectsSlip() throws {
  let tap = try floorFrame(time: 4, shift: 0, reportedX: 0)
  let a = try floorFrame(time: 1, shift: 24, reportedX: 0.51)
  let b = try floorFrame(time: 2, shift: 12, reportedX: 0.25)
  let c = try floorFrame(time: 3, shift: 8, reportedX: 8.0 / 48)
  let fit = SpinFit.register([a, b, c], placement: tap, pad: testPose.position)
  #expect(fit.count == 3)
  print(
    "textured joint", fit.map { $0.depth.positionBound ?? -1 },
    fit.map { $0.depth.launchBound ?? -1 })
  #expect(fit[0].depth.camera.position.x < 0.51)
  #expect(fit[0].depth.positionBound != nil)
  let slipped = try floorFrame(time: 1, shift: 24, reportedX: 1)
  let bad = SpinFit.register([slipped, b, c], placement: tap, pad: testPose.position)
  #expect(bad[0].depth.positionBound == nil)
  let blank = try floorFrame(time: 4, shift: 0, reportedX: 0, blank: true)
  let lost = SpinFit.register([a, b, c], placement: blank, pad: testPose.position)
  #expect(lost.allSatisfy { $0.depth.positionBound == nil })
}
