import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func theRequiredStepScalesWithRangeAndReachesFifteenDegrees() throws {
  let unit = Point(1, 0, 0)
  for r: Point in [[0, 0, -2], [0, -1.2, -3], [1, -0.4, -2], [-1, -0.5, -2]] {
    let length = try #require(ParallaxLeg.baseline(ray: r, along: unit))
    let end = r - length * unit
    let dot = (r * end).sum() / (r.length * end.length)
    #expect(abs(acos(dot) - .pi / 12) < 1e-9)
  }
  let atTwo = try #require(ParallaxLeg.baseline(ray: [0, 0, -2], along: unit))
  #expect((0.535...0.537).contains(atTwo))
  #expect(ParallaxLeg.baseline(ray: unit, along: unit) == nil)
  #expect(ParallaxLeg.baseline(ray: [.nan, 0, -2], along: unit) == nil)
  #expect(ParallaxLeg.baseline(ray: [0, 0, -2], along: .zero) == nil)
}

@Test func aPairedViewPricesSettlingAndOnlyTheUnsharedPartOfTheTurn() {
  let translation = ParallaxLeg.seconds(length: 0.6, speed: 0.2, turn: 0, tilt: 0)
  let concurrent = ParallaxLeg.seconds(length: 0.6, speed: 0.2, turn: 0.18, tilt: -0.3)
  let longer = ParallaxLeg.seconds(length: 0.6, speed: 0.2, turn: -0.45, tilt: -0.3)
  #expect(translation > 3 && translation == concurrent)
  #expect(longer > 5)
}

private let centre = Point(0, 1.26, 0)

private func pick(
  _ survey: Survey, budget: Double = 400, now: Double = 1.1,
  heading: Double = 0, excluded: [Point] = []
) -> ParallaxLeg? {
  let body = SimulatedWorld.pose(at: centre, yaw: 0)
  let pose = PoseEstimate(
    time: 1, state: .locked, body: body, camera: body, velocity: .zero,
    error: 0.025, confidence: 0.92, velocityError: 0.08)
  let t = Telemetry(
    receivedAt: 1, flight: .flying, height: 1.2, velocity: .zero,
    attitude: [0, heading, 0], gimbalPitch: 0)
  var planner = Parallax()
  return planner.best(
    pose: pose, packet: t, profile: SimulatedWorld.profile, now: now, survey: survey,
    box: [0.82, 0.72, 0.82], back: centre, remaining: budget, price: 21, excluded: excluded)
}

@Test func sidewaysStepsRequireARealSubjectAndAProvedReturn() throws {
  let w = SimulatedWorld()
  var survey = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  for x: Int32 in -12...11 {
    for z: Int32 in -14...7 {
      for y: Int32 in 2...14 { survey.volume.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(pick(survey) == nil)
  for x: Int32 in -12...11 {
    for z: Int32 in -16 ... -9 { survey.volume.terrain[Key(x, 0, z)] = 0 }
  }
  let leg = try #require(pick(survey))
  #expect(leg.end.z == 0 && leg.end.y == centre.y && abs(leg.end.x) > 0.52)
  #expect(leg.score > 0 && !leg.samples.isEmpty && leg.pitch < 0)
  #expect(abs(leg.steering(from: leg.end, yaw: 0)) <= 0.09)
  #expect(pick(survey, budget: 72) == nil)
  #expect(pick(survey, now: 1.7) == nil)
  #expect(pick(survey, heading: .nan) == nil)
  let alternate = try #require(pick(survey, excluded: [leg.end]))
  #expect((alternate.end - leg.end).length > Routes.spacing)
  for x: Int32 in [-7, 6] { survey.volume.mark(Key(x, 7, 0), solid: true) }
  #expect(pick(survey) == nil)
}

@Test func explorerStartsTheFirstBaselineWithoutAStationaryQuarterTurn() async throws {
  try await launchStep(DroneExplorer())
}

private func launchStep(_ explorer: isolated DroneExplorer) throws {
  let w = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: w.spinScan(rgb: false, extended: true), space: w.space,
    profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: centre, yaw: 0)
  var first: FlightWish?
  var pitch = 0.0
  for i in 0...270 {
    let time = Double(i) / 10
    let pose = PoseEstimate(
      time: time, state: .locked, body: body, camera: body, velocity: .zero,
      error: 0.025, confidence: 0.92, velocityError: 0.08)
    let t = Telemetry(
      receivedAt: time, flight: .flying, motorsOn: true, batteryPercent: 94,
      height: 1.2, velocity: .zero, attitude: .zero, gimbalPitch: pitch)
    let wish = explorer.wish(pose: pose, telemetry: t, now: time)
    pitch = wish.gimbalPitch ?? pitch
    if i > 210, wish.velocity.length > 0 || wish.turn != 0 {
      first = wish
      break
    }
  }
  let wish = try #require(first)
  #expect(wish.phase == .explore && abs(wish.turn) <= 0.09)
  #expect(abs(wish.velocity.x) > 0 && abs(wish.velocity.z) < 1e-6)
  let position = explorer.goalPosition
  let goal = try #require(position)
  #expect((goal - centre).length > 0.52)
}

@Test func onlyDistinctOpticalCentresCanRetireAPair() {
  var planner = Parallax()
  let point = Point(0, 0, -2)
  let end = Point(0.6, 0, 0)
  let lens = SimulatedWorld.lens
  planner.commit(ParallaxLeg(
    start: .zero, end: end, aim: point, pitch: 0, speed: 0.2, score: 1, samples: [point],
    corridor: MotionPrice(box: Point(repeating: 0.80), stop: 0.1)), now: 0)
  planner.observe(camera: SimulatedWorld.pose(at: .zero, yaw: 0), picture: 1, lens: lens)
  planner.observe(camera: SimulatedWorld.pose(at: .zero, yaw: 0.4), picture: 2, lens: lens)
  planner.observe(camera: SimulatedWorld.pose(at: end, yaw: 0), picture: 2, lens: lens)
  planner.observe(camera: SimulatedWorld.pose(at: end, yaw: 0), picture: 1.9, lens: lens)
  planner.observe(camera: SimulatedWorld.pose(at: end, yaw: .pi), picture: 3, lens: lens)
  #expect(planner.seen[Key(point)]?.covered == false)
  planner.observe(camera: SimulatedWorld.pose(at: end, yaw: 0), picture: 4, lens: lens)
  #expect(planner.seen[Key(point)]?.covered == true)
}
