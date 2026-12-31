import Foundation
import Testing
@testable import DroneKit

// The reviewer’s floor projection with the simulator’s normalized intrinsics.
// Only actual views at the commanded pitch refresh a floor cell.
private final class ProjectedFloor: FreeSpace, @unchecked Sendable {
  var seen = [Double](repeating: -9, count: 41*41)
  var pitch = 0.0
  var ceiling: Double? { 4 }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double {
    p.y + u.y*limit - h.y > -1 && p.y + u.y*limit + h.y < 4 ? limit : 0
  }
  func look(height: Double, time: Double) {
    for i in 0..<41 {
      for j in 0..<41 {
        let x = Double(i-20)*0.05, forward = Double(j-20)*0.05
        let depth = forward*cos(pitch) - height*sin(pitch)
        let up = -forward*sin(pitch) - height*cos(pitch)
        if depth > 0.1 && abs(x/depth)*0.55 < 0.5 && abs(up/depth)*0.55*16/9 < 0.5 {
          seen[i*41+j] = time
        }
      }
    }
  }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft {
    var oldest = Double.infinity
    for i in 0..<41 where abs(Double(i-20)*0.05 - p.x) <= h.x {
      for j in 0..<41 where abs(Double(j-20)*0.05 + p.z) <= h.z {
        oldest = min(oldest, seen[i*41+j])
      }
    }
    return oldest < 0 ? .unknown : .clear(surfaceHeight: -1, seenAt: oldest)
  }
}

@Test func joinedLookRefreshesMapThroughSimulatorLens() {
  for height in [1.3, 1.45, 1.9] {
    for spoiled in [0.0, 2.0] {
      var profile = testProfile
      profile.gimbalRange = -1.48...1.05
      profile.halfExtents = [0.14,0.06,0.14]
      profile.wind = 0.45
      var f = Fixture(core: testCore(profile, padPicture: .notConnected))
      f.prime()
      let floor = ProjectedFloor()
      floor.pitch = -50 * .pi / 180
      f.pose.velocityError = 0.01
      f.pose.body?.position.y = height - 1
      f.telemetry.height = height
      var command = floor.pitch
      var landed = false
      for tick in 0..<180 {
        let t = Double(tick)/20
        floor.pitch += max(-0.075, min(0.075, command - floor.pitch))
        if t > spoiled { floor.look(height: height, time: 2 + t) }
        f.pose.time = 2 + t
        f.telemetry.receivedAt = f.pose.time
        f.telemetry.gimbalPitch = floor.pitch
        let d = f.core.step(now: 2 + t, wish: .init(phase: .land, gimbalPitch: -1.48),
          pose: f.pose, telemetry: f.telemetry, pictureAt: 2 + t, space: floor,
          appAt: 2 + t, returnSeconds: 0)
        if let pitch = d.gimbalPitch { command = pitch }
        if d.action == .land {
          landed = d.mapOnly && d.helpReason == nil
          break
        }
      }
      #expect(landed, "height \(height), spoiled \(spoiled)")
    }
  }
}

@Test func joinedLostZeroAndFlickerCannotOutwaitDeadline() {
  for flicker in [false, true] {
    var f = Fixture()
    f.prime()
    f.space.halfWidth = 0.8
    f.wish.phase = .hover
    _ = f.step(0)
    var forced = false
    for i in 1...150 {
      f.pose.state = flicker && i % 20 < 7 && i > 10 ? .locked : .lost
      let d = f.step(Double(i)/20)
      if d.action == .land {
        forced = d.helpReason == .landingSiteUnverified && d.driftEmergency
        break
      }
    }
    #expect(forced)
  }
}

@Test func joinedLostHeightOpposesVerticalDrift() {
  var f = Fixture()
  f.prime()
  f.wish.phase = .hover
  _ = f.step(0)
  f.pose.state = .lost
  f.telemetry.height = 1.4
  let d = f.step(0.5)
  #expect(Float(d.sticks.up) < 0 && d.sticks.right == 0 && d.sticks.forward == 0)
}

@Test func joinedFreshPositionRejectsFalseSwayEmergency() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.halfWidth = 0.8
  f.wish.phase = .hover
  f.budget = nil
  for i in 0...400 {
    let t = Double(i)/20
    let v = 0.06 * sin(0.6*t)
    f.telemetry.velocity = [(v*10).rounded()/10,0,0]
    f.pose.velocity = [v,0,0]
    f.pose.body?.position.x = 0.1 * (1 - cos(0.6*t))
    let d = f.step(t)
    if d.action == .land { Issue.record("Sway forced LAND at \(t)"); break }
  }
}

@Test func joinedHighLookRetriesBoundedly() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.pose.body?.position.y = 0.9
  f.telemetry.height = 1.9
  f.wish.phase = .land
  var looks = 0, previous = false
  for tick in 0...400 {
    let steep = f.step(Double(tick)/20).gimbalPitch == -1
    if steep && !previous { looks += 1 }
    previous = steep
  }
  #expect(looks >= 2 && looks <= 3)
}

@Test func joinedTypicalProjectionFitsOnlyAtHeight() {
  for height in [1.45, 1.9] {
    var profile = testProfile
    profile.lens.fx = 0.55
    profile.lens.fy = 0.55 * 16 / 9
    profile.gimbalRange = -1.48...1.05
    profile.halfExtents = [0.14,0.06,0.14]
    profile.wind = 0.45
    var f = Fixture(core: testCore(profile))
    f.prime()
    f.pose.error = 0.01
    f.pose.velocityError = 0.02
    f.pose.body?.position.y = height - 1
    f.telemetry.height = height
    f.showPad = false
    f.wish.phase = .land
    let pitch = f.step(0).gimbalPitch ?? 0
    var image = PadImage(time: 1.5, position: [0,height-1,0])
    image.camera.rotation = [sin(pitch/2),0,0,cos(pitch/2)]
    image.frame.lens = profile.lens
    image.width = 0.70
    image.air = 3
    f.pose.camera = image.camera
    f.pose.time = 1.5
    f.telemetry.gimbalPitch = pitch
    f.telemetry.receivedAt = 1.6
    let d = f.core.step(now: 1.6, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: 1.5, space: f.space, appAt: 1.6, returnSeconds: 1, landingView: image.match())
    #expect((d.action == .land && !d.needsHelp) == (height == 1.9))
  }
}

@Test func joinedCreditExcludesHelpAndMapOnly() {
  for mode: FlightGuardCore.PadPicture in [.required, .notConnected] {
    for blocked in [false, true] {
      var f = Fixture(core: testCore(padPicture: mode))
      f.prime()
      if blocked { f.space.shaft = .blocked }
      f.telemetry.batteryPercent = 20
      let d = f.step(0)
      #expect(d.action == .land)
      #expect(d.verifiedLanding == (mode == .required && !blocked))
      #expect(d.needsHelp == blocked)
    }
  }
}

@Test func joinedLostSignedIntegralAndFixedExpiry() {
  for scenario in 0...6 {
    var f = Fixture()
    f.prime()
    f.space.halfWidth = 0.8
    f.wish.phase = .hover
    _ = f.step(0)
    f.pose.state = .lost
    var first = -1.0
    for i in 1...140 {
      let t = Double(i)/20
      let sign = (i / 10).isMultiple(of: 2) ? 1.0 : -1
      switch scenario {
      case 0: f.telemetry.velocity = [i % 20 < 18 ? 0.2 : 0, 0, 0]
      case 1: f.telemetry.velocity = [0.1, 0, sign * 0.2]
      case 2: f.telemetry.velocity = [0.1 * sign,0,0]
      case 3: f.telemetry.velocity = [0.09,0,0]
      case 4: f.telemetry.velocity = [-0.1,0,0]
      case 5:
        if i % 20 < 6 { continue }
        f.telemetry.velocity = [0.2,0,0]
      default: break
      }
      let d = f.step(t)
      if d.action == .land {
        first = t
        #expect(d.driftEmergency && d.needsHelp)
        break
      }
    }
    if [0,1,4].contains(scenario) { #expect((2...2.2).contains(first)) }
    else { #expect((5...5.9).contains(first)) }
  }
}

@Test func joinedLossDeadlineSurvivesStopButProvedRecoveryClearsIt() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.halfWidth = 0.8
  f.wish.phase = .hover
  _ = f.step(0)
  f.pose.state = .lost
  _ = f.step(1)
  var stopped = f
  stopped.telemetry.height = 1.4
  #expect(stopped.step(2, .stop).sticks == .neutral)
  #expect(stopped.step(6).action == .land)
  f.pose.state = .locked
  _ = f.step(3)
  _ = f.step(3.25)
  #expect(!f.step(3.5).landing)
  f.pose.state = .lost
  #expect(f.step(6).action == .none)
  #expect(f.step(10).action == .land)
}
