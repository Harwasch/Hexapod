import DroneKit
import DroneTrack
import Testing

private struct GroundTest {
  let side = 128
  let k = Lens(fx: 0.75, fy: 0.75, cx: 0.5, cy: 0.5, calibrated: true)
  var pose: PoseEstimate
  var old: SpinScan.Keyframe
  var frame: CameraFrame
  init(shift: Int, seed: UInt32) {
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
      let fixture = GroundTest(shift: shift, seed: UInt32(seed * 31337))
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
  changed.luma[64 * 128 + 64] = 90
  #expect(result(changed) == nil)
  changed = f.frame
  changed.time = 2
  #expect(result(changed) == nil)
}
