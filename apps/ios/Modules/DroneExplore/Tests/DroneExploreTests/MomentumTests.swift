import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private func motionSweep(_ speed: Double = 0, age: Double = 0.12) throws -> BrakeSweep {
  let v = Point(speed, 0, 0)
  let pose = PoseEstimate(
    time: 1, state: .locked, body: SimulatedWorld.pose(at: [0, 1.25, 0], yaw: 0),
    velocity: v, error: 0.03, confidence: 0.9, velocityError: 0.08)
  let t = Telemetry(receivedAt: 1, flight: .flying, height: 1.25, velocity: v)
  return try #require(BrakeSweep(
    pose: pose, telemetry: t, profile: SimulatedWorld.profile, launch: .zero, now: 1 + age))
}

@Test func priceIncludesMomentumBeforeTheFirstStickAndBrakesBeyondTheGoal() throws {
  let atRest = try motionSweep()
  for v in [0.1, 0.2, 0.3] {
    let moving = try motionSweep(v)
    let forecast = atRest.motion(at: v)
    #expect((forecast.box - moving.hoverBox).min() >= -1e-9)
    #expect(forecast.box.x > atRest.hoverBox.x)
    #expect(abs(forecast.stop - (v * 0.47 + v * v / 2.4)) < 1e-9)
  }
}

@Test func marginCoversTheMeasuredUpperDecileWithoutCountingDuplicatePictures() throws {
  var spread = MotionSpread()
  let ordinary = try motionSweep(age: 0.08)
  let late = try motionSweep(age: 0.15)
  for i in 1...10 { spread.observe(i <= 8 ? ordinary : late, picture: Double(i)) }
  for _ in 1...50 { spread.observe(ordinary, picture: 10) }
  spread.observe(ordinary, picture: .nan)
  let price = spread.price(ordinary, speed: 0.1)
  #expect(abs(price.box.x - late.motion(at: 0.1).box.x) < 1e-9)
  #expect(price.margin.x > 0)
  #expect(price.stop == late.motion(at: 0.1).stop)
  let older = try motionSweep(age: 0.21)
  #expect(spread.price(older, speed: 0.1).box.x >= older.motion(at: 0.1).box.x)
}

@Test func aFreeEndpointAloneCannotBuyTheLeg() throws {
  let w = SimulatedWorld()
  var map = Volume(space: w.space, launch: w.launch.position)
  for x: Int32 in -9...10 {
    for z: Int32 in -8...8 {
      for y: Int32 in 1...14 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let p = Point(0, 1.25, 0)
  let forward = Point(1, 0, 0)
  let planned = MotionPrice(box: Point(repeating: 0.8), stop: 0.13)
  let end = p + forward * 0.9
  #expect(map.fits(end, planned.box))
  #expect(!planned.permits(from: p, to: end, in: map))
  let nearer = p + forward * 0.72
  #expect(planned.permits(from: p, to: nearer, in: map))
  map.mark(Key(8, 7, 0), solid: true)
  #expect(!planned.permits(from: p, to: nearer, in: map))
}

@Test func committedBaselineUsesItsOwnPriceAndDoesNotReverseAfterAClosure() throws {
  let w = SimulatedWorld()
  var map = Volume(space: w.space, launch: w.launch.position)
  for x: Int32 in -9...10 {
    for z: Int32 in -8...8 {
      for y: Int32 in 1...14 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let start = Point(0, 1.25, 0)
  let end = start + Point(0.64, 0, 0)
  let leg = ParallaxLeg(
    start: start, end: end, aim: [0, 0, -2], pitch: -0.31, speed: 0.1,
    score: 1, samples: [], corridor: MotionPrice(box: Point(repeating: 0.8), stop: 0.08))
  var plan = Parallax()
  plan.commit(leg, now: 1)
  plan.granted(at: 0.99)
  #expect(!plan.began)
  plan.granted(at: 1.1)
  #expect(plan.began)
  plan.spread.observe(try motionSweep(0.3, age: 0.24), picture: 1.2)
  #expect(plan.active?.stillOpen(in: map) == true)
  map.mark(Key(8, 7, 0), solid: true)
  #expect(plan.active?.stillOpen(in: map) == false)
  plan.finish(at: 1.3, reason: "corridor closed")
  #expect(plan.opposes(start - end, at: 1.4))
  #expect(!plan.opposes([0, 0, 1], at: 1.4))
  #expect(!plan.opposes(start - end, at: 3.4))
}

@Test func nearFloorBandIsPricedBeforeChoosingTheOblique() throws {
  let lens = SimulatedWorld.lens
  let lower = atan((1 - lens.cy) / lens.fy)
  let h = 1.25, half = 0.95, sigma = 0.08, bound = 0.10
  let pitch = ParallaxLeg.floorPitch(
    lens: lens, height: h, half: half, relative: sigma, bound: bound)
  func front(_ tilt: Double) -> Double {
    (h - bound) * (1 - 2 * sigma) / tan(lower - tilt) - bound
  }
  #expect(front(-0.31) < half + Key.size)
  #expect(pitch < 0 && pitch > -0.31)
  #expect(front(pitch) >= half + Key.size - 1e-9)
  #expect(ParallaxLeg.floorPitch(
    lens: lens, height: h, half: half, relative: 0.11, bound: bound) > pitch)
  #expect(ParallaxLeg.floorPitch(
    lens: lens, height: .nan, half: half, relative: sigma, bound: bound) == 0)
}
