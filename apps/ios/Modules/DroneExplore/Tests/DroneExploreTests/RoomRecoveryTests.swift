import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

struct RoomRecoveryTests {
  @Test func aDipHasOneClockAndOneCure() {
    var events = RoomInterruptions()
    #expect(events.record(.confidence, at: 1) == .hold)
    #expect(events.record(.confidence, at: 6) == .hold)
    #expect(events.record(.confidence, at: 7) == .retrace)
    #expect(events.record(.confidence, at: 10) == .returning)
    #expect(events.record(nil, at: 10.5) == .resume)
    #expect(events.record(.confidence, at: 11) == .hold)
  }

  @Test func aClosedPadCannotBecomeAFlightOrLandingByWaiting() {
    var events = RoomInterruptions()
    for t in [0.0, 1, 6, 10, 180] {
      #expect(events.record(.pad, at: t) == .look)
    }
    #expect(events.record(.route, at: 200) == .look)
    #expect(events.record(nil, at: 201) == .resume)
    #expect(events.record(.reserve, at: 202) == .returning)
  }

  @Test func alternatingBadFixesCannotResetTheCureLimit() {
    var events = RoomInterruptions()
    #expect(events.record(.fix, at: 1) == .hold)
    #expect(events.record(.confidence, at: 5) == .hold)
    #expect(events.record(.limits, at: 8) == .retrace)
    #expect(events.record(.landmarks, at: 11) == .returning)
  }

  @Test func wallPairsChangePositionBeforeHeading() {
    let wall = RoomPass.walls(home: [0, 1.26, 0])
    #expect(wall.count == 16)
    for k in stride(from: 0, to: 16, by: 4) {
      let group = wall[k..<k + 4]
      #expect(Set(group.map(\.yaw)).count == 1)
      #expect(Set(group.map(\.position)).count == 2)
      #expect(group.contains { $0.pitch > 0 } && group.contains { $0.pitch < 0 })
    }
  }

  @Test func sharpnessNeedsAFullStationaryPicture() {
    var exposure = RoomShutter()
    #expect(exposure.ready(time: 1, yaw: 0, pitch: 0, speed: 0) == false)
    #expect(exposure.ready(time: 1.1, yaw: 0.02, pitch: 0, speed: 0) == false)
    #expect(exposure.ready(time: 1.2, yaw: 0.02, pitch: 0, speed: 0) == false)
    #expect(exposure.ready(time: 1.2, yaw: 0.02, pitch: 0, speed: 0) == false)
    #expect(exposure.ready(time: 1.5, yaw: 0.02, pitch: 0, speed: 0) == true)
    #expect(exposure.ready(time: 1.6, yaw: 0.02, pitch: 0, speed: 0.04) == false)
  }
}

extension RoomRecoveryTests {
  @Test func threeAttemptsPerPlaceAndCellEvenAcrossAHold() {
    var tries = RoomAttempts()
    let k = Key(1, 3, -2)
    for _ in 1...3 { #expect(tries.claim(k, from: .zero) == true) }
    #expect(tries.claim(k, from: [0.03, 0, -0.02]) == false)
    #expect(tries.claim(Key(1, 4, -2), from: .zero) == true)
    #expect(tries.claim(k, from: [0.5, 0, 0]) == true)
    #expect(tries.claim(k, from: .zero) == false)
  }

  @Test func waitingCannotBuyBackBatteryByRepeatingAPercentage() {
    var clock = RoomClock()
    #expect(clock.update(at: 10, endurance: 720, percent: 50) == 216)
    #expect(clock.update(at: 11, endurance: 720, percent: 51) == 215)
    #expect(clock.update(at: 16, endurance: 720, percent: nil) == 210)
    #expect(clock.update(at: 17, endurance: 720, percent: 40) == 144)
  }
}

extension RoomRecoveryTests {
  @Test func aWiderBoxIsNotEvidenceOfANewHit() throws {
    let world = SimulatedWorld(home: 3, seed: 3)
    let home = try RoomFlightTests().makePlan().home
    let current = home + Point(0.8, 0, 0)
    var volume = Volume(space: world.space, launch: world.launch.position)
    for x: Int32 in -5...9 {
      for y: Int32 in 1...13 {
        for z: Int32 in -5...5 { volume.mark(Key(x, y, z), solid: false) }
      }
    }
    let small = Point(repeating: 0.2)
    let large = Point(repeating: 0.36)
    let corner = Key(-3, Key(home).y, 0)
    volume.mark(corner, solid: true)
    #expect(volume.clear(current, home, small))
    #expect(!volume.clear(current, home, large))
    var trace = RoomCorridor()
    trace.sample(map: volume, p: current, home: home, box: large, now: 1)
    #expect(trace.blockers == [corner])
    trace.sample(map: volume, p: current, home: home, box: small, now: 2)
    #expect(trace.blockers.isEmpty)
    #expect(volume.state(corner) == .solid)
    for n in 1...3 {
      volume.mark(corner, solid: false)
      #expect(volume.clear(current, home, large) == (n == 3))
    }
  }
}

extension RoomRecoveryTests {
  @Test func noSideStepWithoutAnApproachFixAndACompleteLocalReturn() {
    for cause: RoomInterruptions.Cause in [
      .confidence, .limits, .camera, .fix, .current, .pad, .route, .reserve,
    ] {
      #expect(!RoomBaseline.permits(cause, approach: true, supported: true, canReturn: true))
    }
    for cause: RoomInterruptions.Cause in [.unavailable, .landmarks] {
      #expect(!RoomBaseline.permits(cause, approach: false, supported: true, canReturn: true))
      #expect(!RoomBaseline.permits(cause, approach: true, supported: false, canReturn: true))
      #expect(!RoomBaseline.permits(cause, approach: true, supported: true, canReturn: false))
      #expect(RoomBaseline.permits(cause, approach: true, supported: true, canReturn: true))
    }
  }

  @Test func shortBaselineReversesAndHasAHardDeadline() throws {
    let p = Point(0, 1.26, 0)
    let cell = Key(Point(0, 1.26, -1))
    let left = RoomBaseline.options(from: p, lookingAt: cell, home: p)
    #expect(left.count == 2)
    let q = try #require(left.first)
    #expect((0.1...0.2).contains((q - p).length))
    #expect(abs(((q - p) * (cell.centre - p)).sum()) < 1e-10)
    for speed in [0.0, 0.05, 0.1, 0.2] {
      var attempt = RoomBaseline(origin: p, tip: q, key: cell, now: 1, speed: speed)
      #expect(attempt.next(from: p, now: 1) == (speed == 0 ? p : q))
      #expect(attempt.next(from: q, now: 2) == p)
      #expect(attempt.next(from: p, now: 12) == nil)
    }
  }
}

extension RoomRecoveryTests {
  @Test func aLandmarkNeedsANewRangeInItsOwnPixel() {
    let p = Point(0, 1.26, 0)
    let target = p + Point(0, 0, -2)
    var d = DepthView(
      time: 1, width: 9, height: 9, metres: Array(repeating: 0, count: 81),
      lens: SimulatedWorld.lens, camera: SimulatedWorld.pose(at: p, yaw: 0), relativeError: 0.05)
    #expect(RoomBaseline.range(at: target, in: d) == false)
    d.metres[40] = 2
    #expect(RoomBaseline.range(at: target, in: d) == true)
    #expect(RoomBaseline.range(at: p + Point(0, 0, 2), in: d) == nil)
    d.metres[40] = 0.4
    #expect(RoomBaseline.range(at: target, in: d) == false)
  }
}

extension RoomRecoveryTests {
  @Test func stayOnTheVerifiedBearingWhenTheFirstCornerIsCutShort() {
    let home = Point(0, 1.26, 0)
    let proposed = RoomPass.walls(home: home)[0]
    #expect(RoomPass.canSweep(first: proposed, admitted: proposed.position))
    #expect(!RoomPass.canSweep(first: proposed, admitted: home + Point(-0.72, 0, 0)))
  }
}

extension RoomRecoveryTests {
  @Test func aimKeepsTheCellAndAnIndependentWall() throws {
    var wall = LandmarkField()
    let p = Point(0, 1.26, 0)
    for i in -5...5 {
      for j in -3...3 {
        wall.add(p + Point(Double(i) * 0.46, Double(j) * 0.36, -3))
      }
    }
    let ray = Point(0, -0.86, -1.24)
    func look(_ field: LandmarkField) -> RoomView? {
      RoomLook.choose(
        ray: ray, from: p, yaw: 0, pitch: 0, range: -1.3...0.6, field: field,
        lens: SimulatedWorld.lens)
    }
    #expect(look(LandmarkField()) == nil)
    let view = try #require(look(wall))
    #expect(view.pitch > atan2(ray.y, -ray.z))
    let support = RoomLook.separate(ray: ray, view: view, field: wall, lens: SimulatedWorld.lens)
    #expect(support?.established == true)
    #expect(RoomLook.enough(support))
    var sparse = LandmarkField.Support()
    sparse.count = 40
    sparse.cells = 6
    #expect(!RoomLook.enough(sparse))
    sparse.cells = 7
    #expect(RoomLook.enough(sparse))
    #expect(RoomLook.separate(ray: -ray, view: view, field: wall, lens: SimulatedWorld.lens) == nil)
  }

  @Test func rangeMarginIsStrictAndRelativeToTheSurface() {
    #expect(RoomLook.slack(distance: 0.714, surface: 1, bound: 0.108, relative: 0.089) < 1e-12)
    #expect(RoomLook.slack(distance: 0.8, surface: 1, bound: 0.108, relative: 0.089) < 0)
    #expect(RoomLook.slack(distance: 0.8, surface: 1.2, bound: 0.108, relative: 0.089) > 0)
    #expect(RoomLook.probe(nil) == nil)
    #expect(RoomLook.probe("0") == 0)
    #expect(RoomLook.probe("10") == 0.1)
    #expect(RoomLook.probe("30") == nil)
    #expect(RoomLook.hint(yaw: -.pi / 2).contains("left"))
    #expect(RoomLook.hint(yaw: .pi).contains("behind"))
  }
}

extension RoomRecoveryTests {
  @Test func wallAdviceRequiresRepeatedRefusalsOnOneWall() {
    var shortage = RoomLook.Shortage()
    #expect(shortage.update(yaw: 0, now: 1) == nil)
    #expect(shortage.update(yaw: nil, now: 13) == nil)
    #expect(shortage.update(yaw: 0, now: 14) == nil)
    #expect(shortage.update(yaw: .pi / 2, now: 26) == nil)
    #expect(shortage.update(yaw: .pi / 2, now: 38)?.contains("right wall") == true)
  }
}
