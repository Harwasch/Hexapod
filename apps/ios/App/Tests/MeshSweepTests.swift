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

@Test(arguments: [20.0, 80.0], [30, 60])
func constantHeightWallSweep(degreesPerSecond: Double, fps: Int) {
  var admission = MeshAdmission()
  var meter = MotionBlurMeter()
  var map = MeshCoverage()
  var previous: MeshCameraSample?
  var fade: [Float] = []
  var partial = false
  for frame in 0...(5 * fps) {
    let t = Double(frame) / Double(fps)
    let yaw = (t - 2.5) * degreesPerSecond * .pi / 180
    let x = (t - 2.5) * 0.3
    let c = cos(yaw), s = sin(yaw)
    meter.update(time: t, transform: [
      c, 0, s, x, 0, 1, 0, 0, -s, 0, c, 0, 0, 0, 0, 1
    ], focalPx: 3000, shutterS: 1.0 / 250, depthM: 1.2)
    let pose = MeshPose(x: SIMD3(Float(c), 0, Float(-s)), z: SIMD3(Float(s), 0, Float(c)),
      origin: SIMD3(Float(x), 0, 0))
    let camera = MeshCameraSample(pose: pose, time: t)
    defer { previous = camera }
    guard admission.admit(t) else { continue }
    defer { admission.complete() }
    let view = observation(camera: camera, previous: previous)
    // Intersect each landscape depth ray with the plane z = -1.2 m.
    let row = (0..<256).map { column -> Float in
      let rayX = (Double(column) + 0.5 - 128) / 200
      return Float(1.2 / (c + s * rayX))
    }
    // Re-anchor and reverse vertex order without moving the wall in world space.
    let shift: Float = frame.isMultiple(of: 2) ? 0 : 0.5
    let anchor = MeshPose(x: SIMD3(0, 0, 1), z: SIMD3(-1, 0, 0),
      origin: SIMD3(shift, 0, -1.2))
    let normal = anchor.rotate(SIMD3(1, 0, 0))
    fade = (-2...2).map { i in
      let worldX = Float(shift == 0 ? i : -i) * 0.1 + 0.02
      let point = anchor.position(SIMD3(0, 0.02, shift - worldX))
      return view.observe(point: point, normal: normal, coverage: &map) { x, _ in row[x] }.opacity
    }
    if frame == 0 { #expect(fade.allSatisfy { $0 == 1 }) }
    partial = partial || fade.contains { $0 > 0 && $0 < 1 }
    #expect(fade.allSatisfy { $0 > 0 })
  }
  #expect(meter.level == .tooFast && !meter.angularOK)
  #expect(map.cells.count == 5)
  if degreesPerSecond == 20 {
    #expect(partial)
    #expect(fade.contains(0.25))
  } else {
    #expect(map.cells.values.allSatisfy { $0.filledBins == 0 })
    #expect(fade == [1, 1, 1, 1, 1])
  }
}

@Test func landscapeDepthUsesOpticalAxisAndRejectsOccluders() {
  let view = observation(camera: .init(pose: MeshPose(), time: 1),
    previous: .init(pose: MeshPose(), time: 0))
  for distance: Float in [1, 2, 3] {
    // Off-centre, above and to the right. Only one pixel has valid depth.
    let point = SIMD3<Float>(0.201, 0.101, -1) * distance
    var pixels = [Float](repeating: 0, count: 256 * 144)
    var map = MeshCoverage()
    func hit(_ depth: Float) -> Bool {
      pixels[51 * 256 + 168] = depth
      return view.observe(point: point, normal: SIMD3(0, 0, 1), coverage: &map) { x, y in
        pixels[y * 256 + x]
      }.visible
    }
    #expect(hit(distance + 0.09))
    #expect(hit(distance - 0.09))
    #expect(!hit(distance - 0.11))
    #expect(!hit(distance + 0.11))
    #expect(!hit(.nan))
    #expect(!hit(0))
    let weight = map.cells.values.first?.binWeights.max() ?? 0
    #expect((weight > 0) == (distance < map.rule.range))
  }
}

@Test func depthConfirmedWallAcceptsEitherNormalWindingButRejectsGrazingViews() {
  let view = observation(camera: .init(pose: MeshPose(), time: 1),
    previous: .init(pose: MeshPose(), time: 0))
  func credit(_ normal: SIMD3<Float>, depth: Float = 1) -> Float {
    var map = MeshCoverage()
    _ = view.observe(point: SIMD3(0, 0, -1), normal: normal, coverage: &map) { _, _ in depth }
    return map.cells.values.first?.binWeights.max() ?? 0
  }
  #expect(credit(SIMD3(0, 0, 1)) == 1)
  #expect(credit(SIMD3(0, 0, -1)) == 1)
  #expect(credit(SIMD3(1, 0, -0.5)) == 0)
  #expect(credit(SIMD3(0, 0, -1), depth: 0.6) == 0)
}

@Test func invisibleVerticesCannotExhaustCoverage() {
  var rule = MeshCoverageRule()
  rule.capacity = 2
  var map = MeshCoverage(rule: rule)
  let view = observation(camera: .init(pose: MeshPose(), time: 1),
    previous: .init(pose: MeshPose(), time: 0))
  for z: Float in [1, -4, -1] {
    _ = view.observe(point: SIMD3(0, 0, z), normal: SIMD3(0, 0, 1),
      coverage: &map) { _, _ in -z }
  }
  #expect(map.cells[rule.key(SIMD3(0, 0, -1))]?.filledBins == 1)
}

@Test(arguments: [30, 60])
func slowerCueStillAllowsSharpWallViewsAndRingCredit(fps: Int) {
  var meter = MotionBlurMeter()
  var coverage = MeshCoverage()
  var guidance = ScanGuidance()
  var previous: MeshCameraSample?
  var admission = MeshAdmission()
  let wall = SIMD3<Float>(0, 0, -1.2)
  var fades: [Float] = []
  // 0.2 m/s sideways at 1.2 m and 1/250 s is 2 recorded pixels of smear.
  for i in 0...(4 * fps) {
    let t = Double(i) / Double(fps)
    let x = (t - 2) * 0.2
    let level = meter.update(time: t, transform: [
      1, 0, 0, x, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1
    ], focalPx: 3000, shutterS: 1.0 / 250, depthM: 1.2)
    let camera = MeshCameraSample(pose: MeshPose(origin: SIMD3(Float(x), 0, 0)), time: t)
    defer { previous = camera }
    guard t >= 0.5, admission.admit(t) else { continue }
    defer { admission.complete() }
    #expect(level == .slowDown)
    let view = observation(camera: camera, previous: previous)
    let result = view.observe(point: wall, normal: SIMD3(0, 0, 1), coverage: &coverage) { _, _ in 1.2 }
    #expect(result.visible)
    fades.append(result.opacity)
    guidance.update(.init(center: wall, camera: camera.pose.origin, observedCells: 1,
      shortSpreadFraction: result.opacity, timestamp: t), blur: 1, now: t)
  }
  #expect(!fades.isEmpty && fades.allSatisfy { $0 == 0.75 })
  #expect(guidance.tip == .slower)
  #expect(guidance.completedSectors != 0)
}

@Test(arguments: [30, 60], [0.0, 0.5])
func trackedWallSweepWithHandheldHeightAndTilt(fps: Int, heightPhase: Double) {
  var admission = MeshAdmission()
  var map = MeshCoverage()
  var previous: MeshCameraSample?
  let wall = (-2...2).map { SIMD3<Float>(Float($0) * 0.1, 0, -1.2) }
  var firstClear: Double?
  for frame in 0...(7 * fps) {
    let t = Double(frame) / Double(fps)
    let x = (t - 3.5) * 0.3
    let y = 0.2 * cos(2 * .pi * (t + heightPhase) / 2.8)
    let yaw = atan2(x, 1.2)
    let pitch = atan2(y, hypot(x, 1.2)) + 0.03 * sin(2 * t)
    let c = Float(cos(yaw)), s = Float(sin(yaw))
    let cp = Float(cos(pitch)), sp = Float(sin(pitch))
    let pose = MeshPose(x: SIMD3(c, 0, -s), y: SIMD3(-s * sp, cp, -c * sp),
      z: SIMD3(s * cp, sp, c * cp), origin: SIMD3(Float(x), Float(y), 0))
    let camera = MeshCameraSample(pose: pose, time: t)
    defer { previous = camera }
    guard admission.admit(t) else { continue }
    defer { admission.complete() }
    let view = observation(camera: camera, previous: previous)
    for point in wall {
      _ = view.observe(point: point, normal: SIMD3(0, 0, 1), coverage: &map) { col, row in
        let dx = (Float(col) + 0.5 - 128) / 200
        let dy = (72 - Float(row) - 0.5) / 200
        return 1.2 / (pose.z.z - dx * pose.x.z - dy * pose.y.z)
      }
    }
    if firstClear == nil, wall.allSatisfy({ map.opacity(at: $0) == 0 }) { firstClear = t }
  }
  let rings = wall.map { (map.cells[map.rule.key($0)]?.filledBins ?? 0) >> 1 }
  print("Tracked wall at \(fps) fps, phase \(heightPhase) s, ring counts \(rings.map(\.nonzeroBitCount)), clear at \(firstClear ?? .infinity) s")
  #expect((firstClear ?? .infinity) <= 7)
  if heightPhase == 0.5 { #expect(rings.contains { $0.nonzeroBitCount == 3 }) }
}

@Test func distanceHintNeedsDepthConfirmationAndSharpnessEvenOutsideTheCoverageMap() {
  let camera = MeshCameraSample(pose: MeshPose(), time: 1)
  let sharp = observation(camera: camera, previous: .init(pose: MeshPose(), time: 0))
  var coverage = MeshCoverage()
  func hint(_ view: MeshObservation, depth: Float) -> MeshHint {
    view.observe(point: SIMD3(0, 0, -3), normal: SIMD3(0, 0, -1),
      coverage: &coverage) { _, _ in depth }.hint
  }
  #expect(hint(sharp, depth: 3) == .closer)
  #expect(hint(sharp, depth: 1) == .diagonal)
  #expect(hint(observation(camera: camera, previous: nil), depth: 3) == .diagonal)
  #expect(coverage.cells.isEmpty)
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

@Test func motionCueStopsWithCamera() {
  let before = MeshCameraSample(pose: MeshPose(), time: 0)
  let stationary = MeshCameraSample(pose: MeshPose(), time: 0.03)
  #expect(!observation(camera: stationary, previous: nil).motionVisible)
  #expect(!observation(camera: stationary, previous: before).motionVisible)
  var moved = MeshPose()
  moved.origin.x = 0.01
  let after = MeshCameraSample(pose: moved, time: 0.03)
  #expect(observation(camera: after, previous: before).motionVisible)
}
