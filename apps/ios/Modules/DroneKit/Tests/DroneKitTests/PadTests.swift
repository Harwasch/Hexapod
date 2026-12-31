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
    #expect(held.gimbalPitch == testProfile.gimbalRange.lowerBound)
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
  #expect(crossing.gimbalPitch == testProfile.gimbalRange.lowerBound)
  #expect(crossing.sticks.forward > 0 && crossing.sticks.forward <= 0.23)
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
  #expect(!look.landing && look.sticks.right > 0 && look.sticks.right <= 0.1)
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
