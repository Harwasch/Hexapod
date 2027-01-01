import Foundation
import DroneKit
import DroneSimulated
@testable import DroneTrack
import Testing

private struct GroundTest {
  let side = 128
  let k = Lens(fx: 0.75, fy: 0.75, cx: 0.5, cy: 0.5, calibrated: true)
  var pose: PoseEstimate
  var old: SpinScan.Keyframe
  var frame: CameraFrame
  init(shift: Int, seed: UInt32, distinctExterior: Bool = true) {
    let q = SIMD4(-0.5.squareRoot(), 0, 0, 0.5.squareRoot())
    let past = Pose(position: [0, 1, 0], rotation: q)
    let current = Pose(position: [Double(shift) / 96, 1, 0], rotation: q)
    pose = PoseEstimate(
      time: 1, state: .locked, body: current, camera: current,
      velocity: .zero, error: 0.01, confidence: 0.9)
    func image(_ offset: Int) -> [UInt8] {
      var bytes = [UInt8]()
      for y in 0..<128 {
        for x in 0..<128 {
          let i = UInt32(truncatingIfNeeded: y * 128 + x + offset)
          // Keep the nearly periodic interior to challenge the moved-patch
          // veto. A clean positive also needs uniquely located surroundings.
          if distinctExterior, max(abs(x + offset - 64), abs(y - 64)) > 25 {
            var mixed = i &+ seed
            mixed = (mixed ^ (mixed >> 16)) &* 0x7feb352d
            mixed = (mixed ^ (mixed >> 15)) &* 0x846ca68b
            bytes.append(60 + UInt8(mixed >> 25))
            continue
          }
          let random = ((i &* 1_664_525 &+ seed) &* 2_246_822_519) >> 27
          bytes.append(UInt8(62 + ((x + offset + y) & 1) * 87) + UInt8(random))
        }
      }
      return bytes
    }
    let base = CameraFrame(time: 0, width: 128, height: 128, luma: image(0), lens: k)
    frame = CameraFrame(time: 1, width: 128, height: 128, luma: image(shift), lens: k)
    var d = DepthView(
      time: 0, width: 64, height: 64, metres: Array(repeating: 1, count: 4096),
      lens: k, camera: past, relativeError: 0.01)
    d.positionBound = 0.01
    old = SpinScan.Keyframe(picture: base, depth: d)
  }
  func compare(_ now: Double = 1) -> GroundAppearance {
    GroundAppearance.compare(frame, pose: pose, now: now, reference: old, floorY: 0, radius: 0.16)
  }
}

@Test func oneExposureNeverClearsAnUnmatchedPatch() {
  var failures = 0
  var attacks = 0
  var clean = 0
  for seed in 1...5 {
    for shift in [-4, 1, 5] {
      let fixture = GroundTest(shift: shift, seed: UInt32(seed * 31337), distinctExterior: false)
      if case .unchanged(let pixels) = fixture.compare() {
        clean += 1
        #expect(pixels[64 * 128 + 64] == fixture.frame.luma[64 * 128 + 64])
        #expect(pixels[0] == nil)
      }
      for attack in 0..<9 {
        var f = fixture
        let cx = 56 + seed * 3
        let cy = 64 - shift
        for i in f.frame.luma.indices {
          let x = (i % 128) - cx
          let y = (i / 128) - cy
          let a = f.frame.luma[i]
          switch attack {
          case 0: if x * x + 2 * y * y < 256 || (abs(y) < 5 && x < 0) { f.frame.luma[i] = 136 }
          case 1: if abs(x) < 6 && abs(y) < 6 { f.frame.luma[i] = 204 }
          case 2: if x == y / 3 { f.frame.luma[i] = 42 }
          case 3: if x + y < 0 { f.frame.luma[i] = a / 2 }
          case 4: f.frame.luma[i] = a / 8
          case 5: if i > 0 { f.frame.luma[i] = a / 2 + fixture.frame.luma[i - 1] / 2 }
          case 6:
            f.frame.luma[i] = 108
            f.old.picture.luma[i] = i == 0 ? 110 : 108
          case 7: if x == 0 && y == 0 { f.frame.luma[i] = a + 1 }
          default: if x == 0 && y == 0 { f.frame.luma[i] = a ^ 127 }
          }
        }
        attacks += 1
        if case .unchanged = f.compare() {
          failures += 1
          Issue.record("False clear on attack \(attack) seed \(seed)")
        }
      }
    }
  }
  print("Simulated ground clean", clean, "false unchanged", failures, "of", attacks)
  #expect(clean == 15 && failures == 0)
}

@Test func landingRejectsIncompleteOrUnboundEvidence() {
  let a = GroundTest(shift: 1, seed: 11)
  #expect(a.compare(1.3) == .unknown)
  for i in 0..<10 {
    var f = a
    switch i {
    case 0: f.old.depth.metres[32 * 64 + 32] = .nan
    case 1: f.old.depth.metres[32 * 64 + 32] = 0.85
    case 2: f.old.depth.positionBound = nil
    case 3: f.frame.lens.calibrated = false
    case 4: f.pose.time = 0.99
    case 5: f.pose.body!.position.x = 0.6
    case 6: f.pose.source = .gps
    case 7: f.pose.camera!.rotation = [0, 0, 0, 1]
    case 8: f.old.picture.luma.removeLast()
    default: f.frame.luma = f.old.picture.luma
    }
    #expect(f.compare() == .unknown)
  }
}

@Test func registeredViewIsBoundToThisExposure() {
  let f = GroundTest(shift: 1, seed: 11)
  let s = LandingSurface(source: .spin, centre: [1.0 / 96, 0, 0], halfWidth: 0.25,
    error: 0.04, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
  func result(_ frame: CameraFrame) -> LandingView? {
    LandingCheck.compare(frame, pose: f.pose, now: 1, reference: f.old, surface: s, drift: 0.01)
  }
  #expect(result(f.frame)?.time == 1)
  var changed = f.frame
  changed.luma[64 * 128 + 64] += 1
  #expect(result(changed) != nil)
  for y in 62...66 {
    for x in 62...66 { changed.luma[y * 128 + x] += 6 }
  }
  #expect(result(changed) == nil)
  changed = f.frame
  changed.luma[64 * 128 + 64] = 230
  #expect(result(changed) == nil)
  changed = f.frame
  changed.time = 2
  #expect(result(changed) == nil)
}

@Test func blindIntervalNeverCreatesEvidence() throws {
  var f = GroundTest(shift: 1, seed: 11)
  f.frame.lens = Lens(fx: 0.55, fy: 0.55 * 16 / 9, cx: 0.5, cy: 0.5, calibrated: true)
  f.pose.camera?.rotation = [sin(-0.74), 0, 0, cos(-0.74)]
  let v = try #require(LandingVisibility(frame: f.frame, pose: f.pose, halfWidth: 0.21,
    verticalError: 0))
  #expect(v.minimumHeight > 0.5 && v.minimumHeight < 0.6)
  #expect(v.gap(now: 1, lastClear: nil, height: 0.3, contactHeight: 0.06, descentSpeed: 0.42) == nil)
  f.pose.camera?.rotation = [sin(-Double.pi / 12), 0, 0, cos(-Double.pi / 12)]
  #expect(LandingVisibility(frame: f.frame, pose: f.pose, halfWidth: 0.21, verticalError: 0) == nil)
}

private struct PadMap: FreeSpace {
  let answer: LandingShaft
  func landingShaft(at position: SIMD3<Double>, halfExtents: SIMD3<Double>) -> LandingShaft {
    answer
  }
  func freeTravel(from start: SIMD3<Double>, along direction: SIMD3<Double>,
    halfExtents: SIMD3<Double>, limit: Double) -> Double { 0 }
}

@Test func groundMapNeedsBothIndependentRangesAndAnOpenShaft() throws {
  let f = GroundTest(shift: 1, seed: 11)
  let profile = DroneProfile(model: "Simulated", simulated: true, halfExtents: [0.08, 0.03, 0.08],
    lens: f.k, gimbalRange: (-Double.pi / 2)...0, fullStick: StickCalibration(right: 1,
      up: 1, forward: 1, turn: 1, braking: 1, takeOffExcursion: 1), flightSeconds: 500)
  let t = Telemetry(receivedAt: 1, flight: .flying, gimbalPitch: -Double.pi / 2)
  let good = LandingShaft.clear(surfaceHeight: 0, seenAt: 0.9)
  func view(_ key: SpinScan.Keyframe, _ answer: LandingShaft) -> LandingView? {
    let check = LandingCheck(scan: SpinScan(vertices: [], triangles: [], keyframes: [key],
      launch: key.depth.camera))
    return check.assess(f.frame, pose: f.pose, now: 1, telemetry: t, profile: profile,
      map: PadMap(answer: answer), since: 0.1).view
  }
  let match = try #require(view(f.old, good))
  #expect(match.surface.minimumReturns >= 2 && match.time == 1)
  #expect(view(f.old, .blocked) == nil)
  #expect(view(f.old, .unknown) == nil)
  #expect(view(f.old, .clear(surfaceHeight: 0.15, seenAt: 0.9)) == nil)
  #expect(view(f.old, .clear(surfaceHeight: 0, seenAt: 0)) == nil)
  var bad = f.old
  bad.depth.metres[32 * 64 + 32] = 0
  #expect(view(bad, good) == nil)
  bad = f.old
  bad.depth.positionBound = nil
  #expect(view(bad, good) == nil)
  bad.depth.positionBound = 0.03
  #expect(view(bad, good) == nil)
}

@Test func padChecksRejectBadTrackingAmbiguityAndLocalChanges() {
  let f = GroundTest(shift: 1, seed: 11)
  let s = LandingSurface(source: .spin, centre: [1.0 / 96, 0, 0], halfWidth: 0.25,
    error: 0.04, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
  for i in 0..<12 {
    var a = f
    switch i {
    case 0: a.pose.source = .gps
    case 1: a.pose.error = 0.10
    case 2: a.pose.state = .lost
    case 3: a.frame.lens.calibrated = false
    case 4: a.old.depth.camera.rotation.x = .nan
    case 5: a.frame.luma[64 * 128 + 64] ^= 127
    case 6: a.frame.luma.removeLast()
    case 7: a.old.depth.metres.removeLast()
    case 8: a.old.picture.luma = a.frame.luma
    case 9: a.old.depth.metres[32 * 64 + 32] = .nan
    case 10: a.old.depth.relativeError = .infinity
    default:
      for k in a.frame.luma.indices {
        a.frame.luma[k] = (k + k / 128) % 2 == 0 ? 60 : 175
        a.old.picture.luma[k] = 235 - a.frame.luma[k]
      }
    }
    #expect(LandingCheck.compare(a.frame, pose: a.pose, now: 1, reference: a.old,
      surface: s, drift: 0.01) == nil)
  }
}

@Test func approachCoverageUsesTheExposureAndNeverRetimesAPartialView() throws {
  var f = GroundTest(shift: 1, seed: 11)
  f.frame.lens = Lens(fx: 0.55, fy: 0.55 * 16 / 9, cx: 0.5, cy: 0.5, calibrated: true)
  for degrees in [45.0, 50.0, 55.0] {
    let angle = -degrees * Double.pi / 180
    f.pose.camera = Pose(position: [0, 1.2, 1.1], rotation: [sin(angle / 2), 0, 0, cos(angle / 2)])
    f.pose.body?.position = [0, 1.2, 1.1]
    let ahead = try #require(LandingCoverage(frame: f.frame, pose: f.pose, centre: .zero,
      halfWidth: 0.55, verticalError: 0.05))
    #expect(ahead.full && ahead.polygon.count == 4)
    let below = try #require(LandingCoverage(frame: f.frame, pose: f.pose, centre: [0, 0, 1.1],
      halfWidth: 0.55, verticalError: 0.05))
    #expect(!below.full && below.exposure == 1)
    #expect(below.polygon.allSatisfy { $0.y < 1.1 })
  }
  f.frame.time = 1.2
  #expect(LandingCoverage(frame: f.frame, pose: f.pose, centre: .zero, halfWidth: 0.55,
    verticalError: 0.05) == nil)
}

@Test func registeredApproachUsesCameraPoseWhenTelemetryPitchDiffers() throws {
  let w = 320, h = 180
  let lens = Lens(fx: 0.55, fy: 0.55 * 16 / 9, cx: 0.5, cy: 0.5, calibrated: true)
  let oldCamera = Pose(position: [0, 1.5, 0], rotation: [-sqrt(0.5), 0, 0, sqrt(0.5)])
  var seed: UInt32 = 409
  let texture: [UInt8] = (0..<(w * h)).map { _ in
    seed = seed &* 1664525 &+ 1013904223
    return 57 + UInt8(seed >> 25)
  }
  let old = CameraFrame(time: 0, width: w, height: h, luma: texture, lens: lens)
  var d = DepthView(time: 0, width: 96, height: 54, metres: Array(repeating: 1.5, count: 96 * 54),
    lens: lens, camera: oldCamera, relativeError: 0.002)
  d.positionBound = 0.005
  let base = Pose(position: .zero, rotation: [0, 0, 0, 1])
  let check = LandingCheck(scan: SpinScan(vertices: [], triangles: [],
    keyframes: [.init(picture: old, depth: d)], launch: base))
  let profile = DroneProfile(model: "Simulated", simulated: true, halfExtents: [0.08, 0.03, 0.08],
    lens: lens, gimbalRange: -1.48...0, fullStick: StickCalibration(right: 1, up: 1, forward: 1,
      turn: 1, braking: 1, takeOffExcursion: 1), flightSeconds: 500)
  let info = Telemetry(receivedAt: 1, flight: .flying, gimbalPitch: 0)
  let map = PadMap(answer: .clear(surfaceHeight: 0, seenAt: 0.8))
  for angle in [45.0, 50.0, 55.0] {
    let pitch = -angle * .pi / 180
    let camera = Pose(position: [0, 1.2, 1.1], rotation: [sin(pitch / 2), 0, 0, cos(pitch / 2)])
    let fix = PoseEstimate(time: 1, state: .locked, body: Pose(position: camera.position,
      rotation: base.rotation), camera: camera, velocity: .zero, error: 0.01, confidence: 0.9)
    var live = CameraFrame(time: 1, width: w, height: h,
      luma: Array(repeating: 0, count: w * h), lens: lens)
    for y in 0..<h {
      let v = (89.5 - Double(y)) / 176
      let z = -1.2 / (sin(pitch) + v * cos(pitch))
      let b = 89.5 + (1.1 + z * (v * sin(pitch) - cos(pitch))) * 176 / 1.5
      guard b >= 0, b < Double(h - 1) else { continue }
      for x in 0..<w {
        let a = 159.5 + (Double(x) - 159.5) * z / 1.5
        guard a >= 0, a < Double(w - 1) else { continue }
        let k = Int(b) * w + Int(a)
        let dx = a - Double(Int(a)), dy = b - Double(Int(b))
        let top = Double(texture[k]) * (1 - dx) + Double(texture[k + 1]) * dx
        let bottom = Double(texture[k + w]) * (1 - dx) + Double(texture[k + w + 1]) * dx
        live.luma[y * w + x] = UInt8((top * (1 - dy) + bottom * dy).rounded())
      }
    }
    let result = check.assess(live, pose: fix, now: 1, telemetry: info,
      profile: profile, map: map, since: 0.1)
    #expect(result.status == .matched)
    #expect(result.view?.surface.centre == .zero)
    #expect(result.coverage?.full == true)
  }
}

@Test func groundMapCombinesOnlyDirectBoundedReturnsFromDistinctExposures() throws {
  let fixture = GroundTest(shift: 1, seed: 11)
  var first = fixture.old
  first.depth.positionBound = 0.025
  first.depth.relativeError = 0.012
  var second = first
  second.depth.time = 0.5
  second.picture.time = 0.5
  let home = SIMD3<Double>.zero
  func measured(_ a: SpinScan.Keyframe, _ b: SpinScan.Keyframe) -> LandingSurface? {
    SpinPad(frames: [a, b], home: home, limit: 0.012)?.surface(centre: home, width: 0.32, top: 2)
  }
  #expect(measured(first, first) == nil)
  let plane = try #require(measured(first, second))
  #expect(plane.error >= 0.025 && plane.minimumReturns >= 2)
  var conflict = second
  conflict.depth.metres[35 * 64 + 35] = 0.80
  #expect(measured(first, conflict) == nil)
  for y in 32..<40 {
    for x in 32..<40 {
      first.depth.metres[y * 64 + x] = 0
      second.depth.metres[y * 64 + x] = 0
    }
  }
  #expect(measured(first, second) == nil)
}

@Test func groundMapMeasuresTheHandheldSpinWithoutPerfectDepth() throws {
  let scan = SimulatedWorld(home: 1, seed: 1).spinScan(rgb: false, extended: true)
  let frames = scan.keyframes.filter { $0.depth.camera.isDownward }
  let pad = try #require(SpinPad(frames: frames, home: scan.launch.position, limit: 0.012))
  let height = try #require(pad.height(at: scan.launch.position))
  let surface = try #require(pad.surface(centre: [0, height, 0], width: 0.65, top: 2))
  #expect(abs(height) <= surface.error)
  #expect(surface.minimumReturns >= 2)
}

@Test func groundMapLearnsOnlyTheClimbAndDoesNotRefreshOnApproach() throws {
  let f = GroundTest(shift: 1, seed: 11)
  let profile = DroneProfile(model: "Simulated", simulated: true, halfExtents: [0.08, 0.03, 0.08],
    lens: f.k, gimbalRange: (-Double.pi / 2)...0, fullStick: StickCalibration(right: 1,
      up: 1, forward: 1, turn: 1, braking: 1, takeOffExcursion: 1), flightSeconds: 500)
  var check = LandingCheck(scan: SpinScan(vertices: [], triangles: [], keyframes: [],
    launch: Pose(position: .zero, rotation: [0, 0, 0, 1])))
  var key = f.old
  key.picture.time = 0.2
  key.depth.time = 0.2
  key.depth.relativeError = 0.003
  key.depth.positionBound = 0.03
  let pose = PoseEstimate(time: 0.2, state: .locked, body: key.depth.camera, camera: key.depth.camera,
    velocity: [0, 0.5, 0], error: 0.01, confidence: 0.9)
  let map = PadMap(answer: .clear(surfaceHeight: 0, seenAt: 0.9))
  let info = Telemetry(receivedAt: 1, flight: .flying)
  func current(_ c: LandingCheck, _ launch: Double) -> LandingCheck.Assessment {
    c.assess(f.frame, pose: f.pose, now: 1, telemetry: info, profile: profile, map: map, since: launch)
  }
  #expect(current(check, 0.1).status == .noReference)
  check.learn(key.picture, depth: key.depth, pose: pose,
    telemetry: .init(receivedAt: 0.2, flight: .takingOff), since: 0.1)
  key.picture.luma = f.frame.luma
  check.learn(key.picture, depth: key.depth, pose: pose,
    telemetry: .init(receivedAt: 0.2, flight: .flying), since: 0.1)
  let view = try #require(current(check, 0.1).view)
  guard case .depth(let time) = view.surface.source else {
    Issue.record("Missing climb stamp")
    return
  }
  #expect(time == 0.2 && view.time == 1)
  #expect(current(check, 0.3).view == nil)
}

@Test func groundRingCannotFollowAMovedPatchOrUseItToLocateItself() {
  let f = GroundTest(shift: 1, seed: 11)
  let surface = LandingSurface(source: .spin, centre: [1.0 / 96, 0, 0], halfWidth: 0.25,
    error: 0.04, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
  func check(_ picture: CameraFrame) -> LandingView? {
    LandingCheck.compare(picture, pose: f.pose, now: 1, reference: f.old,
      surface: surface, drift: 0.01)
  }
  #expect(check(f.frame) != nil)
  var moved = f.frame, isolated = f.frame
  for y in 0..<128 {
    for x in 0..<128 {
      let i = y * 128 + x
      if (39...88).contains(x), (39...88).contains(y) {
        moved.luma[i] = f.frame.luma[i + 2]
      } else { isolated.luma[i] = 120 }
    }
  }
  #expect(check(moved) == nil)
  #expect(check(isolated) == nil)
}

@Test func groundLightUsesSurroundingsAndPreservesLocalChanges() {
  let f = GroundTest(shift: 1, seed: 11)
  let s = LandingSurface(source: .spin, centre: [1.0 / 96, 0, 0], halfWidth: 0.25,
    error: 0.04, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
  var frame = f.frame
  frame.luma = frame.luma.map { $0 + 7 }
  func check(_ frame: CameraFrame) -> LandingView? {
    LandingCheck.compare(frame, pose: f.pose, now: 1, reference: f.old, surface: s, drift: 0.01)
  }
  #expect(check(frame) != nil)
  for y in 55...70 {
    for x in 55...70 { frame.luma[y * 128 + x] -= 7 }
  }
  #expect(check(frame) == nil)
  frame.luma = f.frame.luma.map { $0 + 18 }
  #expect(check(frame) == nil)
}

@Test func groundPlainNeedsIndependentSurroundingsAndDecodedColour() {
  var f = GroundTest(shift: 1, seed: 11)
  let s = LandingSurface(source: .spin, centre: [1.0 / 96, 0, 0], halfWidth: 0.2,
    error: 0.04, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
  for y in 42...85 {
    for x in 42...85 {
      f.frame.luma[y * 128 + x] = 120
      f.old.picture.luma[y * 128 + x + 1] = 120
    }
  }
  func check(_ f: GroundTest) -> LandingView? {
    LandingCheck.compare(f.frame, pose: f.pose, now: 1, reference: f.old, surface: s, drift: 0.01)
  }
  #expect(check(f) == nil)
  f.frame.rgb = f.frame.luma.flatMap { [$0, $0, $0] }
  f.old.picture.rgb = f.old.picture.luma.flatMap { [$0, $0, $0] }
  #expect(check(f) != nil)
  var changed = f
  changed.frame.rgb?[3 * (64 * 128 + 64)] = 175
  #expect(check(changed) == nil)
  changed = f
  changed.frame.luma[64 * 128 + 64] += 26
  #expect(check(changed) == nil)
  f.frame.luma = Array(repeating: 120, count: 128 * 128)
  #expect(check(f) == nil)
}

@Test func groundReferencesRespectTheMeasuredAreaTimeAndViewpoint() throws {
  var bank = GroundReferences()
  let f = GroundTest(shift: 1, seed: 3)
  var key = f.old
  for i in 0..<9 {
    key.picture.time = Double(i)
    key.depth.time = Double(i)
    key.depth.camera.position.y = 0.5 + Double(i) * 0.25
    bank.insert(key)
  }
  #expect(bank.entries.count == 6)
  let camera = try #require(bank.entries.first?.camera)
  #expect(bank.closest(to: camera, target: .zero, radius: 0.25, since: 0,
    before: 10)?.camera == camera)
  #expect(bank.closest(to: camera, target: .zero, radius: 0.25, since: 9, before: 10) == nil)
  key.picture.time = 9
  bank.insert(key, verified: LandingSurface(source: .spin, centre: .zero, halfWidth: 0.3,
    error: 0.01, slope: 0, relief: 0, clearThrough: 3, minimumReturns: 2))
  #expect(bank.closest(to: camera, target: .zero, radius: 0.25, since: 9, before: 10) != nil)
  #expect(bank.closest(to: camera, target: .zero, radius: 0.31, since: 9, before: 10) == nil)
}

@Test func groundHistoryCountsWholeCellsWithDistinctExposuresAndLatchesAnyChange() {
  var h = LandingHistory()
  func add(_ t: Double, x: Double = 0, changed: Bool = false, repeated: Bool = false,
    age: Double = 0) -> LandingHistory.Proof {
    var picture = GroundTest(shift: 1, seed: 11).frame
    picture.time = t
    picture.luma[0] = repeated ? 0 : UInt8(t * 10)
    let area = LandingSurface(source: .spin, centre: [x, 0, 0], halfWidth: 0.5,
      error: 0.04, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
    return h.record(picture, now: t + age, area: area, changed: changed)
  }
  #expect(add(0, x: -0.125).since == nil)
  #expect(add(0.1, x: 0.125).twice == 48)
  let paired = add(0.2)
  #expect(paired.twice == 64 && paired.since == 0)
  #expect(add(0.3, changed: true).since == nil)
  #expect(add(0.4).vetoed && add(0.5).vetoed)
  #expect(add(1.31, repeated: true).since == 0.5)
  #expect(add(1.41, repeated: true).since == nil)
  #expect(add(2.25, age: 0.1).since == nil)
  #expect(add(2.25).since == nil)
}

@Test func groundSearchWideFixAndLookalikes() throws {
  let s = LandingSurface(source: .spin, centre: .zero, halfWidth: 0.17, error: 0.04,
    slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
  var f = GroundTest(shift: 13, seed: 77)
  f.pose.error = 0.05
  f.pose.camera = f.old.depth.camera
  f.pose.body = f.old.depth.camera
  var seed: UInt32 = 501
  let texture: [UInt8] = (0..<(128 * 128)).map { _ in
    seed = seed &* 1664525 &+ 1013904223
    return UInt8(50 + (seed >> 25))
  }
  func pair(_ shift: Int, pattern: (Int, Int) -> UInt8) -> GroundTest {
    var g = f
    for y in 0..<128 {
      for x in 0..<128 {
        g.old.picture.luma[128 * y + x] = pattern(x, y)
        g.frame.luma[128 * y + x] = pattern(x + shift, y)
      }
    }
    // Different exposure even under an exact period shift.
    g.frame.luma[0] ^= 1
    return g
  }
  func inspect(_ g: GroundTest) -> LandingCheck.Inspection {
    LandingCheck.inspect(g.frame, pose: g.pose, now: 1, reference: g.old, surface: s, drift: 0.01)
  }
  let positive = pair(13) { x, y in texture[y * 128 + x % 128] }
  let match = inspect(positive)
  #expect(match.view != nil)
  let correction = try #require(match.match)
  #expect(abs(correction.offset.x - 13.0 / 96) < 0.001)
  let tile = pair(12) { x, y in texture[(y % 12) * 128 + x % 12] }
  #expect(inspect(tile).match == nil)
  // Two identical patterned runners. Either side of the reported fix
  // explains the whole surround, despite rich texture within each.
  let twins = pair(14) { x, y in texture[y * 128 + x % 28] }
  #expect(inspect(twins).match == nil)
  let blank = pair(4) { _, _ in 123 }
  #expect(inspect(blank).match == nil)
  var moved = positive, replaced = positive
  for y in 47...80 {
    for x in 34...67 {
      let i = y * 128 + x
      moved.frame.luma[i] = positive.frame.luma[i + 5]
      replaced.frame.luma[i] = texture[i + 891]
    }
  }
  for g in [moved, replaced] {
    let result = inspect(g)
    #expect(result.match != nil)
    #expect(result.view == nil)
  }
  var wrongScale = positive
  wrongScale.pose.camera?.position.y = 1.08
  #expect(inspect(wrongScale).view == nil)
  var wrongHeading = positive
  let yaw = 0.12
  wrongHeading.pose.camera?.rotation = SIMD4(-cos(yaw), sin(yaw), sin(yaw), cos(yaw)) / sqrt(2.0)
  #expect(inspect(wrongHeading).view == nil)
}

@Test func groundSearchRequiresConsistentCorrectionsAtSuccessiveExposures() {
  var history = LandingHistory()
  let area = LandingSurface(source: .spin, centre: .zero, halfWidth: 0.5,
    error: 0.04, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 3)
  func see(_ tick: Int, _ x: Double, _ angle: Double, _ scale: Double, _ ref: Double) -> Double? {
    var picture = GroundTest(shift: 1, seed: 11).frame
    picture.time = 1 + Double(tick) / 10
    picture.luma[0] = UInt8(tick)
    let fit = GroundMatch(time: ref, error: 0.02, offset: [x, 0, 0], angle: angle, scale: scale)
    return history.record(picture, now: picture.time, area: area, changed: false, match: fit).since
  }
  #expect(see(0, 0.13, 0, 1, 0) == nil)
  #expect(see(1, -0.13, 0, 1, 0) == nil)
  #expect(see(2, -0.13, 0.023, 1, 0) == nil)
  #expect(see(3, -0.13, 0.023, 1.02, 0) == nil)
  #expect(see(4, -0.13, 0.023, 1.02, 0.2) == nil)
  #expect(see(5, -0.12, 0.022, 1.019, 0.2) == 1.4)
}

@Test func groundReferencesPreferTheStoppedClimbWithoutInventingDepth() throws {
  let f = GroundTest(shift: 1, seed: 411)
  var second = f.old
  second.picture.time = 0.2
  second.depth.time = 0.2
  let scan = SpinScan(vertices: [], triangles: [], keyframes: [f.old, second],
    launch: Pose(position: .zero, rotation: [0, 0, 0, 1]))
  var check = LandingCheck(scan: scan, hardRangeLimit: 0.012)
  var unsupported = LandingCheck(scan: scan)
  var camera = f.old.depth.camera
  camera.position.y = 2.2
  var picture = f.frame
  picture.time = 6
  let pose = PoseEstimate(time: 6, state: .locked, body: camera, camera: camera,
    velocity: .zero, error: 0.01, confidence: 0.9)
  let info = Telemetry(receivedAt: 6, flight: .flying)
  let noMap = unsupported.learnClimb(picture, pose: pose, telemetry: info, since: 1)
  #expect(!noMap)
  var moving = pose
  moving.velocity = [0, 0.2, 0]
  let onMove = check.learnClimb(picture, pose: moving, telemetry: info, since: 1)
  #expect(!onMove)
  var uncertain = pose
  uncertain.error = 0.02
  let poorPose = check.learnClimb(picture, pose: uncertain, telemetry: info, since: 1)
  #expect(!poorPose)
  var wrong = pose
  wrong.camera?.rotation = [0, 0, 0, 1]
  let badPitch = check.learnClimb(picture, pose: wrong, telemetry: info, since: 1)
  #expect(!badPitch)
  let captured = check.learnClimb(picture, pose: pose, telemetry: info, since: 1)
  #expect(captured)
  picture.luma[2] = 0
  let replaced = check.learnClimb(picture, pose: pose, telemetry: info, since: 1)
  #expect(!replaced)
  var bank = GroundReferences()
  bank.insert(.init(picture: picture, camera: camera, bound: 0.03, depth: nil, verified: nil))
  bank.insert(f.old, verified: LandingSurface(source: .spin, centre: .zero, halfWidth: 0.4,
    error: 0.01, slope: 0, relief: 0, clearThrough: 2, minimumReturns: 2))
  let chosen = try #require(bank.closest(to: f.old.depth.camera, target: .zero,
    radius: 0.3, since: 0, before: 7))
  #expect(chosen.picture.time == 6 && chosen.depth == nil)
}
