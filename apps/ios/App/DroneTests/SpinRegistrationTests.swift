import Capture
import DroneKit
import Foundation
import Testing

@testable import DroneSupport

// A downward-looking camera. One pixel is 2/96 m on the floor. The right
// half of the pattern can move independently, like someone crossing the pad.
private func floorFrame(
  time: Double, shift: Int, reportedX: Double, blank: Bool = false,
  moving: Bool = false, range: Float = 2
) throws -> SpinScan.Keyframe {
  let w = 128, h = 96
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
  for _ in ["mirror", "glass door"] {
    let throughPane = try registered(background)
    #expect(throughPane.metres.allSatisfy { $0 == 2 })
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
