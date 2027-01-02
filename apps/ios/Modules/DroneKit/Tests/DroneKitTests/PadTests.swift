import Foundation
import Testing
@testable import DroneKit

@Test func stationaryStopOverEarlierShapeNeedsALiveLook() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.shaft = .clear(surfaceHeight: -1, seenAt: 1)
  _ = f.step(0)
  for t in [1.0, 2, 5] {
    let held = f.step(t, t == 1 ? .stop : .none)
    #expect(held.landing && held.action == .none && held.sticks == .neutral)
    #expect(held.helpReason == .landingSiteUnverified)
    #expect((held.gimbalPitch ?? 1) <= 0)
  }
  f.view = PadImage(time: 7, source: .depth(1)).match()
  #expect(f.step(6).action == .land)
}

struct PadImage {
  var source: LandingSurface.Source = .spin
  var centre: SIMD3<Double> = [0, -1, 0]
  var width = 0.40, error = 0.01, slope = 0.0, relief = 0.01, air = 1.0, drift = 0.01
  var count = 2
  var camera: Pose
  var frame: CameraFrame
  var reference: [UInt8?]

  init(time: Double, source: LandingSurface.Source = .spin, position: SIMD3<Double> = .zero) {
    self.source = source
    let c = 0.5.squareRoot()
    camera = Pose(position: position, rotation: [-c, 0, 0, c])
    let pixels: [UInt8] = (0..<1024).map { ($0 + $0 / 32).isMultiple(of: 2) ? 80 : 160 }
    frame = .init(time: time, width: 32, height: 32, luma: pixels, lens: testProfile.lens)
    reference = pixels.map { $0 }
    centre = [position.x, -1, position.z]
  }

  func match() -> LandingView? {
    let shape = LandingSurface(source: source, centre: centre, halfWidth: width,
      error: error, slope: slope, relief: relief, clearThrough: air, minimumReturns: count)
    return LandingView(surface: shape, drift: drift, camera: camera, picture: frame, reference: reference)
  }
}

@Test func arrivalsAfterTheDepthObservationVetoEvenRetries() {
  // Synthetic luma changes after the measured floor, including a one-pixel cable.
  let base = PadImage(time: 2, source: .depth(1))
  for (name, w, h, delta) in [("person", 12, 21, 50), ("pet", 12, 6, 30), ("toy", 2, 2, 20),
    ("low contrast", 2, 2, 1), ("cable", 1, 22, 1), ("shadow", 18, 12, -20)] {
    var image = base
    for y in 4..<(4+h) {
      for x in 4..<(4+w) {
        let i = 32*y+x
        image.frame.luma[i] = UInt8(Int(image.frame.luma[i]) + delta)
      }
    }
    #expect(image.match() == nil, "admitted \(name)")
    var f = Fixture()
    f.prime()
    #expect(f.step(0, .stop).action == .land)
    f.showPad = false
    f.view = image.match()
    #expect(f.step(1).action == .none)
  }
}

@Test func refuseIncompleteShapeOrUnusableComparison() {
  let base = PadImage(time: 2)
  #expect(base.match() != nil)
  func reject(_ edit: (inout PadImage) -> Void) {
    var bad = base
    edit(&bad)
    #expect(bad.match() == nil)
  }
  reject { $0.count = 0 } // hole
  reject { $0.count = 1 }
  reject { $0.slope = 0.15 }
  reject { $0.error = -0.01 }
  reject { $0.relief = 0.09 }
  reject { $0.drift = -.infinity }
  reject { $0.centre.x = 0.15 }
  reject { $0.camera.rotation = [0,0,0,1] }
  reject { $0.camera.rotation *= 2 }
  reject { $0.camera.position.y = 10 }
  reject { $0.reference[512+16] = nil }
  reject { $0.frame.luma.removeLast() }
  reject { $0.reference.removeLast() }
  reject { $0.frame.luma[528] = 1; $0.reference[528] = 1 }
  reject { $0.frame.luma[528] = 255; $0.reference[528] = 255 }
  reject { // blurred in both views
    $0.frame.luma = $0.frame.luma.map { $0 == 80 ? 119 : 121 }
    $0.reference = $0.frame.luma.map { $0 }
  }
  // Identical recorded samples (e.g. a subpixel wire) cannot expose a change.
  #expect(base.match() != nil)
}

@Test func matchBindsPicturePoseFootprintAndFlight() {
  var base = Fixture()
  base.prime()
  base.showPad = false
  base.space.shaft = .unknown
  func attempt(_ image: PadImage, _ edit: (inout Fixture) -> Void = { _ in }) -> Bool {
    var f = base
    f.view = image.match()
    edit(&f)
    return f.step(1, .stop).action == .land
  }
  let good = PadImage(time: 2)
  #expect(attempt(good))
  #expect(!attempt(PadImage(time: 1.9)))
  #expect(!attempt(PadImage(time: 2, source: .depth(0.1))))
  #expect(!attempt(PadImage(time: 2, source: .depth(2.1))))
  #expect(!attempt(good) { $0.pose.state = .lost })
  #expect(!attempt(good) { $0.pose.error = 0.06 })
  #expect(!attempt(good) { $0.space.shaft = .blocked })
  #expect(!attempt(good) { $0.space.distance = 0 })
  #expect(!attempt(good) { $0.space.shaft = .clear(surfaceHeight: -0.8, seenAt: 2) })
  var change = good
  change.centre.x = 0.075
  #expect(!attempt(change))
  change = good
  change.air = 0.25
  #expect(!attempt(change))
  change = good
  change.drift = 0.08
  #expect(!attempt(change))
  change = good
  change.camera.position.x = 0.01
  #expect(!attempt(change))
  change = good
  change.frame.lens.fx = 1.01
  #expect(!attempt(change))
}

@Test func mapAloneCannotCommitToLanding() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.wish.phase = .land
  let d = f.step(0)
  #expect(!d.landing && d.action == .none)
  f.wish.phase = .goHome
  #expect(f.step(0.1).sticks.forward > 0)
}

@Test func inspectSlowlyAndSettleBeforeExplorerCommit() {
  var f = Fixture()
  f.prime()
  f.wish.phase = .goHome
  let crossing = f.step(0)
  #expect(crossing.gimbalPitch == -50 * Double.pi / 180)
  #expect(Float(crossing.sticks.forward) > 0 && Float(crossing.sticks.forward) <= 0.23)
  f.telemetry.velocity = [0, 0, -0.1]
  f.wish.phase = .land
  let braking = f.step(0.1)
  #expect(!braking.landing && braking.sticks == .neutral && braking.action == .none)
  f.telemetry.velocity = .zero
  #expect(f.step(0.2).action == .land)
  f.wish.phase = .explore
  #expect(f.step(0.3).landing && f.step(0.4).sticks == .neutral)
}

@Test func oneBoundedLookRequiresAirTimeAndDownwardView() {
  var f = Fixture()
  f.prime()
  f.wish = .init(phase: .land, velocity: [9, 9, 9], turn: 4)
  f.space.shaft = .unknown
  f.telemetry.gimbalPitch = -1
  let ready = f
  let look = f.step(0)
  #expect(!look.landing && Float(look.sticks.right) > 0 && Float(look.sticks.right) <= 0.1)
  #expect(look.sticks.turn == 0 && look.sticks.up == 0 && look.sticks.forward == 0)
  f.pose.body?.position.x = 0.08
  #expect(f.step(1.5).sticks.right < 0)
  #expect(f.step(3).sticks == .neutral)
  #expect(f.step(10).sticks == .neutral)
  for i in 0..<7 {
    var held = ready
    switch i {
    case 0: held.space.distance = 0.08
    case 1: held.core.withdrawArea("yard")
    case 2: held.telemetry.gimbalPitch = nil
    case 3: held.budget = 125
    case 4: held.budget = nil
    case 5: held.telemetry.velocity = [0,0,0.1]
    default: held.telemetry.gimbalPitch = 0
    }
    #expect(held.step(0).sticks == .neutral, "case \(i)")
  }
}

@Test func explorerCanRevokeButCannotReleasePersonOrSafety() {
  var f = Fixture()
  f.prime()
  f.wish.phase = .land
  f.space.shaft = .unknown
  #expect(!f.step(0).landing)
  for command: FlightGuardCore.OperatorCommand in [.none, .stop, .land] {
    var request = f
    _ = request.step(0.1, command)
    request.wish.phase = .explore
    let next = request.step(0.2)
    #expect((next.sticks.forward > 0) == (command == .none))
    #expect(next.landing == (command != .none))
  }
  f.telemetry.landingDemanded = true
  #expect(f.step(0.1).action == .land)
  f.telemetry.landingDemanded = false
  f.wish.phase = .explore
  #expect(f.step(0.2).landing)
}

private func lateReturn(_ core: FlightGuardCore = testCore()) -> Fixture {
  var f = Fixture(core: core)
  f.prime()
  f.space.shaft = .unknown
  _ = f.step(0)
  f.telemetry.velocity = [0.5, 0, 0]
  f.pose.body?.position.x = 0.125
  _ = f.step(0.5)
  f.pose.body?.position.x = 0.375
  _ = f.step(1)
  f.telemetry.velocity = .zero
  f.pose.body?.position.x = 0.5
  f.telemetry.batteryPercent = 40 // 80 s left, reserve 40. Old estimate late by one second.
  f.budget = 41
  f.wish = .init(phase: .goHome, velocity: [-0.3,0,0])
  return f
}

@Test func aLateEstimateAllowsOnlyTheProvedReturn() {
  var f = lateReturn()
  let home = f.step(1.5)
  #expect(!home.landing && home.sticks.right < 0 && home.sticks.forward == 0)
  f.budget = 5
  f.wish = .init(phase: .explore, velocity: [0,0,-1], turn: 1)
  let constrained = f.step(1.6)
  #expect(constrained.sticks.forward == 0 && constrained.sticks.turn == 0)
  var missing = f
  missing.budget = nil
  #expect(missing.step(1.7).sticks == .neutral)
  f.space.distance = 0.4
  #expect(f.step(1.7).sticks == .neutral)
  f.space.distance = 10
  #expect(f.step(1.8).sticks.right < 0)
  f.telemetry.batteryPercent = 20
  #expect(f.step(1.9).action == .land)
}

@Test func lateReturnCannotSpendReserveOrCrossUnprovedAir() {
  let start = lateReturn()
  for i in 0..<8 {
    var f = start
    switch i {
    case 0: f.telemetry.batteryPercent = 22 // distance fits, braking and settling do not
    case 1: f.space.distance = 0.4 // enough for the first braking sweep only
    case 2: f.core.withdrawArea("yard")
    case 3: f.budget = nil
    case 4: f.telemetry.velocity = [0, 0, 0.4]
    case 5: f.pose.state = .lost
    case 6: f.space.ceiling = 0.1
    default: f.space.speed = 0.01
    }
    #expect(f.step(1.5).sticks == .neutral, "case \(i)")
  }
  for command: FlightGuardCore.OperatorCommand in [.stop, .land, .landHere] {
    var f = start
    #expect(f.step(1.5, command).sticks == .neutral)
  }
  var ordered = start
  ordered.telemetry.landingDemanded = true
  #expect(ordered.step(1.5).action == .land)
}

@Test func recheckEveryLegAndRejectStaleOrUnderpricedRoutes() {
  let start = lateReturn()
  let path: [SIMD3<Double>] = [[0.5,0,0.2], [0,0,0]]
  func request(_ points: [SIMD3<Double>], stamp: Double = 2.5, travel: Double = 10,
    landing: Double = 20, range: Double = 10) -> Sticks {
    var f = start
    f.homeRoute = .init(time: stamp, points: points, travelSeconds: travel, landingSeconds: landing)
    f.space.distance = range
    return f.step(1.5).sticks
  }
  let first = request(path)
  #expect(first.forward < 0 && first.right == 0)
  #expect(request(path, range: 0.4) == .neutral) // second leg closed
  #expect(request(path, stamp: 2.4) == .neutral)
  #expect(request(path, travel: 20) != .neutral)
  #expect(request(path, travel: 40) == .neutral)
  #expect(request(path, landing: 31) != .neutral)
  #expect(request(path, travel: -1) == .neutral)
  #expect(request(path, landing: -1) == .neutral)
  #expect(request([[0.1,0,0]]) == .neutral)
  #expect(request([[0,0,0.1]]) == .neutral)
  #expect(request([[0,-0.5,0]]) == .neutral)
  #expect(request([[0,1.3,0]]) == .neutral)
  #expect(request([[0.5,0,4], [0,0,0]], travel: 0, landing: 0) == .neutral)
}

@Test func padProofRejectsMalformedGeometryAndMismatchedExposure() {
  func rejects(_ edit: (inout PadImage) -> Void) {
    var image = PadImage(time: 2)
    edit(&image)
    #expect(image.match() == nil)
  }
  rejects { $0.relief = -0.01 }
  rejects { $0.air = .infinity }
  rejects { $0.width = -0.4 }
  rejects { $0.drift = -0.01 }
  rejects { $0.frame.lens.calibrated = false }
  rejects { $0.frame.lens.fx = -1 }
  rejects { $0.frame.lens.fy = -1 }
  rejects { $0.frame.lens.fx = 0.1 }
  rejects { $0.frame.lens.fy = 0.1 }
  rejects { $0.camera.position.y = -2 }
  rejects { $0.centre.z = -0.15 }
  rejects {
    $0.camera.rotation = [-0.3,0,0,0.91.squareRoot()]
    $0.camera.position.z = 1.43
    $0.frame.lens.fx = 0.6
    $0.frame.lens.fy = 0.6
  }
  for shiftPicture in [true, false] {
    var f = Fixture()
    f.prime()
    f.showPad = false
    f.view = PadImage(time: shiftPicture ? 1.9 : 2).match()
    #expect(f.step(1, .stop, at: 0.9).action == .none)
  }
}

@Test func padLookAndReturnNeedRoomForMeasuredBraking() {
  var f = Fixture()
  f.prime()
  f.space.shaft = .unknown
  f.telemetry.gimbalPitch = -1
  f.wish.phase = .land
  f.telemetry.velocity = [0.4,0,0]
  #expect(f.step(0).sticks == .neutral)
  var late = lateReturn()
  late.telemetry.velocity = [-1,0,0]
  #expect(late.step(1.5).sticks == .neutral)
}

@Test func sharedReturnPriceStartsBeforeTheOldExplorerDeadline() {
  var f = lateReturn()
  f.budget = 0.5 / 0.22 + 14
  f.telemetry.batteryPercent = 33 // 26 s to reserve, old scalar would wait
  f.wish.phase = .explore
  f.wish.velocity = [0.5,0,0]
  let d = f.step(1.5)
  #expect(d.reason == .battery && d.sticks.right < 0)
  #expect(FlightGuardCore.returnPrice(travel: 3, landing: 12) == 23)
}

@Test func missingRoutePermitsOnlyAProvedStationarySearch() {
  var f = Fixture()
  f.prime()
  f.budget = nil
  f.pose.velocity = .zero
  f.wish = .init(phase: .turn, turn: 1)
  _ = f.step(0)
  let d = f.step(0.05)
  #expect(d.reason == .noWayHome && d.needsHelp)
  #expect(Float(d.sticks.turn) > 0 && Float(d.sticks.turn) <= 0.04)
  #expect(d.sticks.up == 0 && d.sticks.right == 0 && d.sticks.forward == 0)
  for i in 0...4 {
    var bad = f
    switch i {
    case 0: bad.wish.velocity = [1,1,1]
    case 1: bad.pose.velocity = nil
    case 2: bad.telemetry.attitude?.y = 0.01
    case 3: bad.pose.body?.rotation = [0,0.005,0,0.999987499921874]
    default: bad.pose.body?.position.x = 0.005
    }
    #expect(bad.step(0.1).sticks == .neutral)
  }
  var blocked = f
  blocked.space.distance = 0
  #expect(blocked.step(0.1).sticks == .neutral)
  f.telemetry.velocity = [0.1,0,0]
  #expect(f.step(0.1).sticks == .neutral)
  #expect(f.step(0.2, .stop).sticks == .neutral)
}

@Test func recoveryPrecedesRouteRefusalAndExplorerLanding() {
  var f = Fixture(core: testCore(draft: testDraft(rectangle(x: -1...0.6))))
  f.prime()
  _ = f.step(0)
  f.pose.body?.position.x = 0.5
  f.telemetry.velocity = [0.4,0,0]
  _ = f.step(0.4)
  _ = f.step(0.5)
  f.telemetry.velocity = .zero
  for budget: Double? in [1, nil] {
    var trial = f
    trial.budget = budget
    trial.wish.phase = .land
    let d = trial.step(0.6)
    #expect(d.reason == .recovering && d.sticks.right < 0 && d.action == .none)
  }
}

@Test func roundedBlockCannotEraseReturnThreshold() {
  var f = lateReturn()
  f.telemetry.height = 1.13 // overlapping packet, outside the 12 cm movement tolerance
  let blocked = f.step(1.5)
  #expect(blocked.sticks == .neutral && blocked.reason == .blocked)
  f.telemetry.height = 1
  f.budget = 1
  f.wish = .init(phase: .explore, velocity: [0.2,0,0])
  let recovered = f.step(1.6)
  #expect(recovered.reason == .battery && Float(recovered.sticks.right) < 0)
}

@Test func joinedReturnMaySpendInspectionButNeverReserve() {
  var f = lateReturn()
  f.telemetry.batteryPercent = 25
  let home = f.step(1.5)
  #expect(home.reason == .battery && Float(home.sticks.right) < 0)
  f.telemetry.batteryPercent = 22
  #expect(f.step(1.6).sticks == .neutral)
}

/// The air is free everywhere. Only the confirmed area closes the way.
@Test func sharedReturnKeepsEveryLegInsideTheConfirmedArea() {
  for (shut, moves) in [(false, true), (true, false)] {
    let pond = rectangle("pond", x: -1...1, z: shut ? 1.2...2 : 5...6)
    var f = lateReturn(testCore(draft: testDraft(avoid: [pond])))
    f.homeRoute = .init(time: 2.5, points: [[0.5, 0, 1.5], [0, 0, 1.5], [0, 0, 0]],
      travelSeconds: 10, landingSeconds: 20)
    let d = f.step(1.5)
    #expect(d.reason == .battery && (d.sticks.forward < 0) == moves && (d.sticks == .neutral) != moves)
  }
}

/// The picture proves the pad, but something now stands in the way down.
@Test func mapAloneCanRefuseAPadThePictureCovers() {
  for shaft: LandingShaft? in [nil, .blocked] {
    var f = Fixture()
    f.prime()
    f.showPad = false
    f.wish = .init(phase: .land)
    f.space.shaft = shaft
    var landed = false
    for i in 0..<20 {
      let t = Double(i) / 20
      f.view = PadImage(time: t + f.offset).match()
      landed = landed || f.step(t).action == .land
    }
    #expect(landed == (shaft == nil))
  }
}

@Test func padProofNeedsASteepCamera() {
  for (degrees, accepted) in [(50.0, true), (40.0, false)] {
    let angle = degrees * .pi / 180
    var image = PadImage(time: 2, position: [0, 0, 1 / tan(angle)])
    image.centre = [0, -1, 0]
    image.camera.rotation = [-sin(angle / 2), 0, 0, cos(angle / 2)]
    #expect((image.match() != nil) == accepted, "\(degrees)")
  }
}

/// The radio is silent for 0.6 s. The picture still holds the place, yet the
/// pad below may not be called proved without the controller.
@Test func staleAndHostileRadioProvesNoPad() {
  for silent in [false, true] {
    var f = Fixture(core: testCore(padPicture: .notConnected))
    f.prime()
    f.wish = .init(phase: .hover)
    for i in 0..<12 { _ = f.step(Double(i) / 20) }
    let d = f.step(1.15, .stop, motion: silent ? 0.55 : 1.15, at: 1.1)
    #expect((d.action == .land) == !silent)
  }
}

/// 60 s left, 40 s reserve and a way home of exactly 20 s.
@Test func returnCostBoundaryIsInclusive() {
  for (battery, due) in [(30.0, true), (31.0, false)] {
    var f = Fixture()
    f.prime()
    f.wish = .init(phase: .hover)
    f.budget = 20
    f.telemetry.batteryPercent = .init(battery)
    #expect((f.step(0).reason == .battery) == due, "\(battery)")
  }
}
