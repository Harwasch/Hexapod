import Capture
import DroneKit
import Foundation
import LiveSplat
import Testing

@testable import DroneSupport

let testLens = Lens(fx: 1, fy: 1, cx: 0.5, cy: 0.5, calibrated: true)
let testPose = Pose(position: World(0, 0.05, 0), rotation: SIMD4(0, 0, 0, 1))
let testProfile = DroneProfile(
  model: "fixture", simulated: true, halfExtents: World(0.1, 0.05, 0.1),
  lens: testLens, gimbalRange: -1...1,
  fullStick: StickCalibration(
    right: 1, up: 1, forward: 1, turn: 1, braking: 0.6, takeOffExcursion: 1.2),
  flightSeconds: 900)

func testBox() -> ScanMesh {
  var mesh = ScanMesh()
  for i in 0..<8 {
    mesh.vertices.append(SIMD3(i & 1 == 0 ? -2 : 2, i & 2 == 0 ? 0 : 3, i & 4 == 0 ? -2 : 2))
  }
  for face: SIMD3<UInt32> in [
    [0, 1, 2], [4, 5, 6], [0, 2, 4], [1, 3, 5], [0, 1, 4], [2, 3, 6],
  ] {
    mesh.faces.append(.init(face, classification: 0))
  }
  return mesh
}

@Test func captureHandoff() throws {
  var capture = SpinCapture(origin: 40)
  var frame = CaptureFrame(
    index: 1, timestamp: 2, transform: [-1, 0, 0, 0, 0, 1, 0, 1.5, 0, 0, -1, 0, 0, 0, 0, 1],
    intrinsics: [2, 0, 1, 0, 2, 1, 0, 0, 1], imageWidth: 2, imageHeight: 2, trackingState: "normal",
    depth: DepthReference(file: "depth.f32", confidence: "conf", width: 2, height: 2))
  func append() throws {
    try capture.append(
      frame, luma: [1, 2, 3, 4], depth: [Float(1), .nan, 3, 4].withUnsafeBytes { Data($0) },
      mask: Data([2, 1, 0, 255]), relativeError: 0.04)
  }
  try append()
  #expect(throws: CaptureError.self) { try append() }
  frame.timestamp = 3
  frame.transform[0] = .nan
  #expect(throws: CaptureError.self) { try append() }
  let room = try capture.prepare(mesh: testBox())
  #expect(room.ceiling == 3 && room.floor == 0)
  let scan = try room.scan(launch: testPose)
  #expect(scan.triangles.count == 18)
  let key = try #require(scan.keyframes.first)
  #expect(key.picture.time == 42 && key.picture.lens == testLens)
  #expect(key.depth.camera.rotation.y == 1)
  #expect(key.depth.metres.filter(\.isFinite) == [1])
}

@Test func outlineAndPlacement() throws {
  var room = try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
  #expect(room.drag(edge: 4, outward: 1) == false)
  #expect(room.drag(edge: 0, outward: .nan) == false)
  #expect(room.drag(edge: 0, outward: -4) == false)
  #expect(room.drag(edge: 0, outward: -0.5) == true)
  room.throughDoorways = true
  #expect(room.space.throughDoorways && room.space.outline[0].y == -1.5)
  var depth = DepthView(
    time: 1, width: 20, height: 20, metres: Array(repeating: 1, count: 400), lens: testLens,
    camera: Pose(position: World(0, 1, 0), rotation: SIMD4(-sqrt(0.5), 0, 0, sqrt(0.5))),
    relativeError: 0.01)
  for x in 8...11 { for y in 8...11 { depth.metres[y * 20 + x] = 0.9 } }
  let uv = try #require(room.candidate(in: depth, profile: testProfile))
  #expect(uv == PlanPoint(0.5, 0.5))
  #expect(room.placement(uv: uv, in: depth, profile: testProfile, yaw: 0)?.position.y == 0.05)
  #expect(room.placement(uv: PlanPoint(.nan, 1), in: depth, profile: testProfile, yaw: 0) == nil)
  for x in 1...4 { for y in 1...4 { depth.metres[y * 20 + x] = 0.9 } }
  #expect(room.candidate(in: depth, profile: testProfile) == nil)
  depth.metres[210] = .nan
  #expect(room.placement(uv: uv, in: depth, profile: testProfile, yaw: 0) == nil)
}

@Test func hostileMesh() {
  var mesh = testBox()
  mesh.faces.append(.init([0, 1, .max], classification: 0))
  #expect(throws: CaptureError.self) { try SpinRoom(mesh: mesh, centre: .zero, frames: []) }
  mesh.vertices[0].x = .infinity
  #expect(throws: CaptureError.self) { try SpinRoom(mesh: mesh, centre: .zero, frames: []) }
}
