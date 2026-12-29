import Capture
import Foundation
import LiveSplat
import Testing
@testable import AppSupport

private func observation(
  camera: MeshCameraSample, previous: MeshCameraSample?
) -> MeshObservation {
  MeshObservation(camera: camera, previous: previous, focal: SIMD2(3000, 3000),
    principal: SIMD2(1920, 1080), imageSize: SIMD2(3840, 2160), depthSize: SIMD2(256, 144),
    shutter: 1.0 / 250)
}

@Test(arguments: [30, 60])
func oneWallPassClearsWithoutOrbitOrExtraHeight(fps: Int) {
  func sweep(speed: Float, confidence: UInt8) -> ScanCoverage {
    var admission = MeshAdmission()
    var map = ScanCoverage()
    var previous: MeshCameraSample?
    for frame in 0...fps {
      let time = Double(frame) / Double(fps)
      let pose = MeshPose(origin: SIMD3(speed * Float(time), 0, 0))
      let camera = MeshCameraSample(pose: pose, time: time)
      defer { previous = camera }
      guard admission.admit(time) else { continue }
      defer { admission.complete() }
      observation(camera: camera, previous: previous).accumulate(into: &map,
        depth: { _, _ in 2.5 }, confidence: { _, _ in confidence })
    }
    return map
  }
  let pass = sweep(speed: 0.3, confidence: 1)
  #expect(pass.opacity(at: [0,0,-2.5], time: 1) == 0)
  #expect(pass.fraction > 0.8)
  #expect(sweep(speed: 1, confidence: 2).clearedCount == 0)
  #expect(sweep(speed: 0, confidence: 0).seenCount == 0)
}

@Test func landscapeDepthUsesOpticalAxisAndRejectsOccluders() {
  let view = observation(camera: .init(pose: MeshPose(), time: 1),
    previous: .init(pose: MeshPose(), time: 0))
  for distance: Float in [1, 2, 3] {
    // Off-centre, above and to the right. Only one pixel has valid depth.
    let point = SIMD3<Float>(0.201, 0.101, -1) * distance
    var pixels = [Float](repeating: 0, count: 256 * 144)
    func hit(_ depth: Float) -> Bool {
      pixels[51 * 256 + 168] = depth
      return view.visiblePixel(point, voxel: 0.05) { x, y in pixels[y * 256 + x] } != nil
    }
    #expect(hit(distance + 0.09))
    #expect(hit(distance - 0.09))
    #expect(!hit(distance - 0.11))
    #expect(!hit(distance + 0.11))
    #expect(!hit(.nan))
    #expect(!hit(0))
  }
}

@Test func shutterRequiresNoveltyAndRateLimitsManualRequests() {
  var gate = StillGate()
  #expect(gate.admit(time: 0, manual: false, cells: 7) == false)
  #expect(gate.admit(time: 0, manual: false, cells: 8) == true)
  #expect(gate.admit(time: 0.99, manual: true, cells: 0) == false)
  #expect(gate.admit(time: 1, manual: true, cells: 0) == true)
  #expect(StillGate.prediction(gyro: 0.1, speed: 0.05, distance: 1, focal: 2000, shutter: 0.005) != nil)
  #expect(StillGate.prediction(gyro: 0.01, speed: 0.02, distance: 1, focal: 2000, shutter: 0.005) != nil)
  #expect(StillGate.prediction(gyro: -0.2, speed: 0, distance: 1, focal: 2000, shutter: 0.001) == nil)
}

@Test func formatSwitchIgnoresOnlyTheOldPreviewUntilTheNewStreamStarts() {
  var change = ScanFormatChange(from: [3840, 2160], to: [1920, 1440])
  #expect(change.stale([3840, 2160]) == true)
  #expect(change.stale([1280, 720]) == false)
  #expect(change.stale([1920, 1440]) == false)
  #expect(change.stale([3840, 2160]) == false)
  var same = ScanFormatChange(from: [3840, 2160], to: [3840, 2160])
  #expect(same.stale([3840, 2160]) == false)
}

@Test func handheldModelRoomPasses() throws {
  let sharp = try #require(edgeWidth(1))
  let soft = try #require(edgeWidth(4))
  // Three panels, different depths. Walk laterally twice with slight vertical sway.
  for depth: Float in [1, 1.75, 2.5] {
    var gate = StillGate()
    var map = MeshCoverage(rule: .model())
    let points = (-8...8).flatMap { x in (-4...4).map { y in
      SIMD3<Float>(Float(x) * 0.05 + 0.02, Float(y) * 0.05 + 0.02, -depth)
    }}
    var recovered = 0
    for step in 0...160 {
      let t = Double(step) / 10
      let x = 0.76 * sin(t * .pi / 4)
      let origin = SIMD3<Float>(Float(x), 0.05 * sin(Float(t) * 3), 0)
      let speed = abs(0.76 * .pi / 4 * cos(t * .pi / 4)) + 0.015 * abs(sin(t * 13))
      let angularNoise = 0.04 * cos(17 * t)
      let gyro = abs(speed / Double(depth) + angularNoise)
      guard let prediction = StillGate.prediction(gyro: gyro, speed: speed, distance: Double(depth),
        focal: 2830, shutter: 1.0 / 250) else { continue }
      // Following the panel cancels most sideways motion. Include a missed
      // tracking turn with an actually soft image on each pass.
      let yaw = atan2(origin.x, depth) + 0.012 * cos(Float(t) * 4)
      let c = cos(yaw), s = sin(yaw)
      let pose = MeshPose(x: SIMD3(c, 0, -s), z: SIMD3(s, 0, c), origin: origin)
      let view = observation(camera: .init(pose: pose, time: t), previous: nil)
      let normal = SIMD3<Float>(0.03 * sin(Float(t)), 0, 1)
      let hits = points.filter { point in
        let pixel = view.visiblePixel(point, voxel: map.rule.voxel) { col, _ in
          let dx = (Float(col) + 0.5 - 128) / 200
          return depth / (c + s * dx)
        }
        return pixel != nil && map.still(point: point, normal: normal, camera: origin, time: t,
          focalPixels: 2830, blurPixels: 0, commit: false)
      }
      guard gate.admit(time: t, manual: false, cells: hits.count) else { continue }
      // Use residual image motion to select the luma fixture. An occasional
      // missed pan is soft even if the exposure is short.
      let residual = abs(gyro - speed / Double(depth)) + (step % 80 == 30 ? 0.3 : 0)
      let blur = 2830 * residual / 250 >= 2 ? soft : sharp
      guard blur < Double(map.rule.blurLimitPixels) else { continue }
      if prediction >= 2 { recovered += 1 }
      for p in hits {
        map.still(point: p, normal: normal, camera: origin, time: t, focalPixels: 2830,
          blurPixels: Float(blur), commit: true)
      }
    }
    let green = points.count { map.opacity(at: $0) == 0 }
    print("Model room at \(depth) m: \(green)/\(points.count) green")
    #expect(recovered > 0)
    #expect(green * 4 >= points.count * 3)
  }
}

@Test func modelNeedsBothMeshAndDepthReadiness() {
  #expect(ScanReadiness(model: true, mesh: false, ready: true) == .waitingForMesh)
  #expect(ScanReadiness(model: true, mesh: true, ready: false) == .waitingForDepth)
  #expect(ScanReadiness(model: true, mesh: true, ready: true) == .ready)
  #expect(ScanReadiness(model: false, mesh: false, ready: true) == .ready)
}

private func edgeWidth(_ ramp: Int) -> Double? {
  let width = 768, height = 512, pitch = width + 64
  var data = [UInt8](repeating: 0, count: pitch * height)
  for y in 0..<height {
    for x in 0..<width {
      let phase = x % 32
      let d = min(phase, 32 - phase)
      data[y * pitch + x] = UInt8(30 + 180 * min(d, ramp) / ramp)
    }
  }
  return data.withUnsafeBufferPointer {
    StillGate.edgeWidth(luma: $0, width: width, height: height, pitch: pitch)
  }
}

@Test func sharpnessMeasuresActualLumaAndRejectsEmptyOrSoftTiles() throws {
  #expect(try #require(edgeWidth(1)) < 2)
  #expect(try #require(edgeWidth(4)) >= 2)
  let flat = [UInt8](repeating: 128, count: 512 * 512)
  #expect(flat.withUnsafeBufferPointer {
    StillGate.edgeWidth(luma: $0, width: 512, height: 512, pitch: 512)
  } == nil)
}

@Test func lingeringAtSensorBorderIsSeenButDoesNotEarnALook() {
  var map = ScanCoverage()
  var previous: MeshCameraSample?
  for i in 0...10 {
    let camera = MeshCameraSample(pose: MeshPose(), time: Double(i) / 10)
    observation(camera: camera, previous: previous).accumulate(into: &map,
      depth: { _, _ in 3 }, confidence: { x, _ in x < 6 ? 2 : 0 })
    previous = camera
  }
  #expect(map.seenCount > 0)
  #expect(map.clearedCount == 0)
}

@Test func shortWallVisitsAccumulateAcrossTrackingLoss() {
  var map = ScanCoverage()
  for start in [0.0, 60] {
    let first = MeshCameraSample(pose: MeshPose(), time: start)
    let second = MeshCameraSample(pose: MeshPose(), time: start + 0.125)
    // No pose for reprojection on the first tracked frame of either visit.
    observation(camera: first, previous: nil).accumulate(into: &map,
      depth: { _, _ in 2 }, confidence: { _, _ in 2 })
    #expect(map.clearedCount == 0)
    observation(camera: second, previous: first).accumulate(into: &map,
      depth: { _, _ in 2 }, confidence: { _, _ in 2 })
  }
  #expect(map.opacity(at: [0,0,-2], time: 60.25) == 0.5)
  #expect(map.opacity(at: [0,0,-2], time: 60.375) == 0)
}
