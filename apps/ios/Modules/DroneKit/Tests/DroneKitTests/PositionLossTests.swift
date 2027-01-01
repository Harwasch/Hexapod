import Foundation
import Testing
@testable import DroneKit

@Test func approachKeepsWallsInViewAndWeakLockLevelsImmediately() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.wish = .init(phase: .goHome, gimbalPitch: -1.48)
  #expect(f.step(0).gimbalPitch == -50 * Double.pi / 180)
  f.pose.state = .weak
  let lost = f.step(0.1)
  #expect(lost.gimbalPitch == 0 && lost.sticks == .neutral)
  #expect(f.step(0.2, .stop).gimbalPitch == 0)
}

@Test func aCameraOutageCanRecoverAfterTwoSecondsInsideProvedAir() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  _ = f.step(0)
  f.pose.state = .lost
  for tick in 1...45 {
    let held = f.step(Double(tick) / 20)
    #expect(!held.landing && held.sticks == .neutral && held.action == .none)
  }
  f.pose.state = .locked
  #expect(f.step(2.3).sticks == .neutral)
  #expect(f.step(2.55).sticks == .neutral)
  #expect(f.step(2.81).sticks.forward > 0)
}

@Test func exhaustedCameraBudgetAsksWithoutBlindLanding() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.halfWidth = 2.0
  _ = f.step(0)
  f.pose.state = .lost
  _ = f.step(0.1)
  let exhausted = f.step(4)
  #expect(exhausted.landing && exhausted.needsHelp && exhausted.action == .none)
  var press = f
  #expect(press.step(4.1, .landHere).action == .land)
  #expect(f.step(10).action == .land)
}

@Test func pictureModeCannotBeInferredFromMissingOrUnsolicitedImages() {
  for required in [false, true] {
    var f = Fixture(core: testCore(padPicture: required ? .required : .notConnected))
    f.prime()
    f.wish.phase = .land
    f.showPad = false
    var old = f
    old.showPad = true
    old.wish.phase = .hover
    old.view = PadImage(time: 2).match()
    old.space.shaft = .clear(surfaceHeight: -1, seenAt: 1.4999)
    #expect((old.step(1, .stop).action == .land) == required)
    var lost = f
    lost.pose.state = .weak
    #expect(lost.step(1).action == .none)
    f.space.shaft = .clear(surfaceHeight: -1, seenAt: 1.5)
    let result = f.step(1)
    #expect(result.action == (required ? .none : .land))
    #expect(result.mapOnly == !required)
  }
}

@Test func oneFinalLookCannotBeRestartedByToggling() {
  for toggle in [1, 7, 40] {
    var f = Fixture()
    f.prime()
    f.showPad = false
    _ = f.step(-0.2)
    f.telemetry.height = 1.3
    f.pose.body?.position.y = 0.3
    var steep = [Double](), last = 0.0
    for tick in 0..<1000 {
      let t = Double(tick) / 20
      f.wish = FlightWish(phase: tick / toggle % 2 == 0 ? .land : .hover)
      let d = f.step(t)
      last = d.gimbalPitch ?? last
      if last == -1 { steep.append(t) }
      #expect(d.sticks == .neutral)
    }
    #expect(!steep.isEmpty && steep.last! - steep.first! < (toggle > 7 ? 3.1 : 1.5), "\(toggle)")
  }
}

@Test func approachPhotoCannotPayForTheBlindLastMetre() {
  var image = PadImage(time: 1)
  image.camera.rotation = [-0.42261826174069944,0,0,0.9063077870366499]
  image.centre.z = -1.1
  image.frame.lens.fx = 0.55
  image.frame.lens.fy = 0.55 * 16 / 9
  image.width = 0.59
  let view = image.match()
  #expect(view != nil)
  #expect(view?.covers(.zero, radius: 0.32, since: 0) == false)
  image.centre.z = 0
  #expect(image.match() == nil)
}

@Test func driftMustFitTheMeasuredLandingSquare() {
  for speed in [0.035, 0.1, 0.4] {
    var f = Fixture()
    f.prime()
    f.wish.phase = .land
    f.telemetry.velocity = [speed,0,0]
    f.pose.velocity = f.telemetry.velocity
    #expect((f.step(0).action == .land) == (speed < 0.1))
  }
}

@Test func confirmationOnlyWithinCommittedDescent() {
  for scenario in 0...11 {
    var profile = testProfile
    if scenario == 7 { profile.lens.fx = 0.4; profile.lens.fy = 0.4 }
    var f = Fixture(core: testCore(profile))
    f.prime()
    f.pose.velocityError = 0.01
    f.showPad = false
    var image = PadImage(time: 1)
    image.frame.lens = profile.lens
    image.width = scenario == 7 ? 1.0 : 0.46
    f.view = image.match()
    #expect(f.step(0, .stop).action == .land)
    if scenario != 1 { f.core.landAccepted(at: 1.01) }
    f.view = nil
    f.telemetry.flight = .landing
    var confirmed = false
    for tick in 1...52 {
      if scenario == 8 && (5...10).contains(tick) { continue }
      let t = Double(tick) / 10
      let y = -min(scenario == 2 ? 0.6 : 0.7, t * 0.35)
      f.telemetry.height = y + 1
      f.pose.body?.position.y = y
      if scenario == 3 && tick == 12 { f.space.shaft = .blocked } else { f.space.shaft = nil }
      if scenario == 4 { f.pose.body?.position.x = 0.10 * t }
      if scenario == 5 && tick == 12 { f.pose.state = .lost } else { f.pose.state = .locked }
      if scenario == 6 { f.telemetry.velocity = [0.2,0,0] }
      if scenario == 9 && tick == 11 { f.space.shaft = .clear(surfaceHeight: -0.9, seenAt: t + 1) }
      // A visitor can enter the old footprint while the camera sees only
      // the centre. Unknown or stale support cannot refresh the perimeter.
      if scenario == 10 && tick >= 20 { f.space.shaft = .unknown }
      if scenario == 11 && tick >= 20 { f.space.shaft = .clear(surfaceHeight: -1, seenAt: t + 0.499) }
      if tick >= (scenario == 7 ? 41 : 21) { f.telemetry.confirmationRequestedAt = 1 + t }
      if f.step(t).action == .confirmLanding { confirmed = true }
    }
    #expect(confirmed == (scenario == 0), "scenario \(scenario)")
  }
}

@Test func lossProofCannotGrowOrRefreshOnFlicker() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.halfWidth = 1.0
  f.wish.phase = .hover
  _ = f.step(0)
  f.space.halfWidth = 10
  for tick in 1...40 {
    f.pose.state = tick.isMultiple(of: 2) ? .locked : .lost
    let d = f.step(Double(tick) / 20)
    #expect(d.action == .none && d.sticks == .neutral)
    if tick == 1 { #expect(!d.landing) }
    if tick >= 30 { #expect(d.landing && d.needsHelp) }
  }
  f.pose.state = .locked
  f.wish.phase = .explore
  #expect(f.step(2.19).sticks == .neutral)
  #expect(f.step(2.51).sticks.forward > 0)
  f.pose.state = .lost
  #expect(!f.step(2.6).landing)
  f.core.withdrawArea("yard")
  #expect(f.step(2.65).landing)
}

@Test func lostBudgetUsesRoundedSpeedGustErrorAndExposureAge() {
  func exhausted(_ time: Double, _ width: Double, error: Double = 0.01,
    speed: Double = 0, age: Double = 0) -> Bool {
    var f = Fixture()
    f.prime()
    f.space.halfWidth = width
    f.pose.error = error
    f.wish.phase = .hover
    _ = f.step(age, picture: 0, at: 0)
    f.pose.state = .lost
    f.telemetry.velocity = [speed,0,0]
    return f.step(time + age).landing
  }
  // 0.15 hull + 0.08 margin + 0.03 error + 0.45 wind + sqrt(3)*0.09/0.91.
  #expect(!exhausted(1, 0.89))
  #expect(exhausted(1, 0.88))
  #expect(exhausted(1, 0.89, error: 0.02))
  #expect(exhausted(1, 0.89, speed: 0.1))
  #expect(exhausted(1, 0.89, age: 0.1))
  #expect(!exhausted(0.99, 0.88))
}

@Test func cameraLossNeverExtendsDeadRadioOrAppOrReserve() {
  var f = Fixture()
  f.prime()
  _ = f.step(0)
  f.pose.state = .lost
  _ = f.step(0.1)
  for i in 0...5 {
    var lost = f
    switch i {
    case 0: lost.telemetry.velocity = nil
    case 1: lost.telemetry.attitude = nil
    case 2: lost.telemetry.height = nil
    case 3: lost.telemetry.batteryPercent = nil
    case 4: lost.telemetry.flight = .unknown
    default: lost.telemetry.motorsOn = nil
    }
    #expect(lost.step(1).action == .none)
    #expect(lost.step(2.999).action == .none)
    #expect(lost.step(3).action == .land)
  }
  var silent = f
  #expect(silent.step(2.999, app: 0).action == .none)
  #expect(silent.step(3, app: 0).action == .land)
  f.telemetry.batteryPercent = 20
  #expect(f.step(0.2).action == .land)
}

@Test func climbDisagreementIsNotDeadAircraftTelemetry() {
  var f = Fixture()
  f.prime()
  f.telemetry.flight = .takingOff
  f.telemetry.height = 1.21
  f.showPad = false
  #expect(f.step(0).action == .none)
  #expect(f.step(2).action == .none)
  #expect(f.step(7).action == .none)
}

@Test func padLimitFlickerCannotAuthorizeAMissedFrame() {
  for age in [0.149, 0.151] {
    var f = Fixture()
    f.prime()
    f.showPad = false
    f.view = PadImage(time: 1).match()
    #expect((f.step(age, .stop, picture: 0, at: 0).action == .land) == (age < 0.15))
  }
  for h in [1.19, 1.2, 1.5, 1.51, 2.2, 2.21] {
    var f = Fixture()
    f.prime()
    f.showPad = false
    _ = f.step(0)
    f.pose.body?.position.y = min(0.6, h - 1)
    f.telemetry.height = 1 + (f.pose.body?.position.y ?? 0)
    _ = f.step(0.4)
    f.pose.body?.position.y = h - 1
    f.telemetry.height = h
    f.wish.phase = .land
    let steep = (0..<300).map { f.step(0.8 + Double($0) / 20).gimbalPitch == -1 }
    #expect(steep.contains(true) == (1.2...2.2).contains(h), "\(h)")
  }
}

@Test func repeatedLossCannotResetOnAStaleOrImpossibleFix() {
  var f = Fixture()
  f.prime()
  f.space.halfWidth = 0.6
  f.showPad = false
  _ = f.step(0)
  f.pose.state = .lost
  _ = f.step(0.1)
  f.pose.state = .locked
  _ = f.step(0.2)
  #expect(f.step(0.6, picture: 0.2, at: 0.2).landing)
  #expect(f.step(0.75).landing) // gap between fixes exceeds 0.5
  f.telemetry.attitude?.y = 0.5
  #expect(f.step(0.95).landing)
  f.telemetry.attitude?.y = 0
  #expect(f.step(1).landing)
  #expect(f.step(1.25).sticks == .neutral)
  #expect(f.step(1.51).sticks.forward > 0)
  f.pose.state = .lost
  f.space.distance = 0
  #expect(f.step(1.52).landing)
}

@Test func lossIncludesPriorCommandVisualSpeedAndCeiling() {
  for i in 0...3 {
    var f = Fixture()
    f.prime()
    f.wish.phase = i == 0 ? .explore : .hover
    f.space.halfWidth = 0.99
    if i == 1 { f.pose.velocity = [0.25,0,0] }
    if i == 2 { f.space.ceiling = 0.88 }
    _ = f.step(0)
    f.pose.state = .lost
    #expect(f.step(1).landing == (i != 3), "case \(i)")
  }
}

@Test func actualPitchStopRequiresEnoughHeightForTheWholePad() {
  var profile = testProfile
  profile.lens.fx = 0.55
  profile.lens.fy = 0.55 * 16 / 9
  profile.gimbalRange = -1.48...1.05
  profile.halfExtents = [0.14,0.06,0.14]
  profile.wind = 0.45
  for h in [1.2, 1.5] {
    var f = Fixture(core: testCore(profile))
    f.prime()
    _ = f.step(0)
    var image = PadImage(time: 1.5, position: [0,h-1,0])
    image.camera.rotation = [-sin(0.74),0,0,cos(0.74)]
    image.frame.lens = profile.lens
    image.air = 2
    image.width = 0.56
    f.pose.time = 1.5
    f.pose.body?.position.y = h - 1
    f.pose.velocityError = 0.01
    f.pose.camera = image.camera
    f.telemetry.height = h
    f.telemetry.receivedAt = 1.5
    let d = f.core.step(now: 1.5, wish: .init(phase: .land), pose: f.pose,
      telemetry: f.telemetry, pictureAt: 1.5, space: f.space, appAt: 1.5,
      returnSeconds: 1, landingView: image.match())
    #expect(d.landing == (h == 1.5))
    #expect((d.action == .land) == (h == 1.5))
  }
}

@Test func sustainedDriftDuringRefusalMustRunOutOfRoomBeforeLanding() {
  for i in 0...6 {
    var f = Fixture()
    f.prime()
    f.showPad = false
    f.wish.phase = .hover
    f.budget = nil
    _ = f.step(0)
    var first: Double?
    for tick in 1...165 {
      let time = Double(tick) / 20
      let speed = i == 1 ? 0.03 : i == 2 && tick.isMultiple(of: 2) ? -0.1 : 0.1
      if i == 3 && (8...13).contains(tick % 20) { continue }
      f.telemetry.velocity = [speed, 0, 0]
      f.pose.velocity = f.telemetry.velocity
      f.pose.body?.position.x = i == 2 ? 0 : speed * time
      f.space.distance = i == 4 ? 10 : 0.6
      if i == 5 { f.pose.state = .lost }
      if i == 6 { f.wish.phase = .explore; f.wish.velocity = [0.1,0,0]; f.budget = 1 }
      let d = f.step(time)
      if d.action == .land && first == nil {
        #expect(d.driftEmergency && d.helpReason == .landingSiteUnverified)
        first = time
      }
    }
    // 10 cm/s carries it half a metre off in five seconds, whatever the room.
    // In 60 cm the way down alone takes 40, so a second of proof is all there
    // is. At 3 cm/s it also loses ground against our own steering: that wind is
    // the steering and the drift together.
    #expect((first != nil) == [0, 1, 3, 4, 5].contains(i), "case \(i)")
    if let first {
      let times: [Int: ClosedRange<Double>] = [0: 0.9...5.6, 1: 3...8.3, 3: 0.9...5.6, 4: 4.5...5.6, 5: 2...2.15]
      let time = times[i] ?? 0...0
      #expect(time.contains(first), "case \(i) \(first)")
    }
  }
}

@Test func failedHoldAfterCameraLossSumsSignedReadings() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.halfWidth = 0.8
  f.wish.phase = .hover
  _ = f.step(0)
  f.pose.state = .lost
  f.telemetry.velocity = [0.1,0,0]
  for i in 1...40 { #expect(f.step(Double(i) / 20).action == .none) }
  let d = f.step(2.05)
  #expect(d.driftEmergency && d.action == .land && d.sticks == .neutral)
  f.telemetry.velocity = .zero
  f.pose.state = .locked
  #expect(f.step(3.1).action == .land)
}

/// A tilt just after a re-found place loses it again. Level for one unbroken
/// second, then slowly down. A forced landing never waits for it.
@Test func levelCameraUntilThePlaceIsFirm() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.wish = .init(phase: .goHome, gimbalPitch: -1.48)
  let goal = -50 * Double.pi / 180
  #expect(f.step(0).gimbalPitch == goal)
  for start in [0.1, 2.0] {   // the second loss comes in the middle of the tilt
    f.pose.state = .lost
    #expect(f.step(start).gimbalPitch == 0)
    f.pose.state = .locked
    var last = 0.0
    for tick in 1...(start < 1 ? 36 : 170) {
      let t = Double(tick) / 20
      let pitch = f.step(start + t).gimbalPitch ?? 9
      if t <= 1.05 { #expect(abs(pitch) < 1e-9) }
      #expect(pitch >= goal && pitch <= last && last - pitch <= 0.0071, "\(start) \(t) \(pitch)")
      last = pitch
    }
    #expect(start < 1 ? last < -0.05 && last > -0.15 : last == goal)
  }
  f.pose.state = .lost
  _ = f.step(11)
  f.pose.state = .locked
  f.telemetry.batteryPercent = 20
  let forced = f.step(11.1)
  #expect(forced.action == .land && forced.gimbalPitch != goal)
}

/// The explorer's trace: a constant landing wish and a short gap now and then
/// made the guard nod between steep and level. One slow look, then one view.
@Test func levelCameraWhileTheLandingWaits() {
  var profile = testProfile
  profile.gimbalRange = -1.48...1.05
  profile.halfExtents = [0.14, 0.06, 0.14]
  profile.wind = 0.45
  profile.lens.fx = 0.55
  profile.lens.fy = 0.55 * 16 / 9
  for kind in ["nil", "level", "steep", "phone"] {
    for every in [16, 60, 100, 10_000] {
      var f = Fixture(core: testCore(profile))
      f.prime()
      _ = f.step(0)
      f.showPad = false
      f.pose.velocityError = 0.01
      f.pose.body?.position.y = 0.95
      f.telemetry.height = 1.95
      f.pose.velocity = .zero
      var pitch = 0.0, old = 0.0, falls = 0, falling = false, lowest = 0.0
      for i in 0..<1200 {
        let gap = i % every == 4
        f.pose.state = gap ? .lost : .locked
        f.wish = FlightWish(phase: kind == "phone" && gap ? .hover : .land,
          gimbalPitch: kind == "level" ? 0 : kind == "steep" ? -1.48 : nil)
        f.telemetry.gimbalPitch = pitch
        let d = f.step(1 + Double(i) / 20)
        #expect(d.action == .none && d.needsHelp)
        let command = d.gimbalPitch ?? old
        if command < old - 1e-9 {
          #expect(old - command <= 0.0071)
          if !falling { falls += 1 }
          falling = true
        } else if command > old { falling = false }
        lowest = min(lowest, command)
        old = command
        pitch += max(-0.075, min(0.075, command - pitch))
      }
      #expect(falls <= 1 && old == 0, "\(kind) every \(every): \(falls) looks, ends at \(old)")
      if every == 16 { #expect(falls == 0) }
      if every == 10_000 { #expect(lowest == -1.48) }
    }
  }
}
