import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

private let lens = SimulatedWorld.lens
private let centre = Point(0, 1, 0)
private let box = Point(repeating: 0.25)
private func room() -> Survey {
  var volume = Volume(space: SimulatedWorld().space, launch: .zero)
  for x: Int32 in -8...8 {
    for y: Int32 in 0...12 {
      for z: Int32 in -8...8 { volume.mark(Key(x, y, z), solid: false) }
    }
  }
  var survey = Survey(volume: volume)
  for x in [-1.6, -0.6, 0.6, 1.6] {
    for y in [-0.85, 0, 0.85] { survey.landmarks.add(centre + Point(x, y, -2)) }
  }
  return survey
}

@Test func imageSpreadMattersEvenForManyBearings() {
  var field = LandmarkField()
  for i in 1...48 { field.add(centre + Point(0, 0, -Double(i) / 2)) }
  let narrow = field.visible(from: centre, yaw: 0, pitch: 0, lens: lens)
  let broad = room().landmarks.visible(from: centre, yaw: 0, pitch: 0, lens: lens)
  #expect(narrow.count == 1 && !narrow.established)
  #expect(broad.established && broad.score > narrow.score)
  #expect(field.visible(from: centre, yaw: .pi, pitch: 0, lens: lens).count == 0)
  #expect(field.visible(from: centre, yaw: .nan, pitch: 0, lens: lens).count == 0)
}

@Test func motionBudgetPaysForDelayAndSidewaysFlow() {
  let slow = VisualGuidance.rate(lens: lens, interval: 0.2, lateral: 0.3, depth: 2)
  #expect((slow + 0.15) * lens.fx * 0.2 <= 0.04)
  #expect(slow < VisualGuidance.rate(lens: lens, interval: 0.1, lateral: 0.3, depth: 2))
  #expect(VisualGuidance.rate(lens: lens, interval: .nan, lateral: 0, depth: 1) == 0)
}

private func guide(
  _ guidance: inout VisualGuidance, _ survey: Survey,
  _ p: Point, confidence: Double = 0.9, state: PoseEstimate.State = .locked,
  wish: FlightWish = .init(phase: .turn, turn: 0.81)
) -> FlightWish {
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  let pose = PoseEstimate(
    time: 1, state: state, body: body, camera: body, error: 0.02, confidence: confidence)
  return guidance.guide(
    wish, survey: survey, body: body, pose: pose, lens: lens, box: box, interval: 0.1, now: 1.1,
    canDetour: true)
}

@Test func sweepBeginsWithParallaxOnlyInsideProvedAir() {
  var guidance = VisualGuidance()
  let wish = guide(&guidance, room(), centre)
  #expect(wish.phase == .explore && wish.velocity.x > 0 && wish.turn > 0 && wish.turn <= 0.1)
  var blocked = room()
  blocked.volume.mark(Key(Point(0.4, 1, 0)), solid: true)
  let reversed = guide(&guidance, blocked, centre)
  #expect(reversed.velocity.x < 0)
  blocked.volume.mark(Key(Point(-0.4, 1, 0)), solid: true)
  #expect(guide(&guidance, blocked, centre).velocity == .zero)
}

@Test func pathStepPrefersVisibleAnchorsOverAnEmptyTurn() {
  var guidance = VisualGuidance()
  let wish = guide(
    &guidance, room(), centre, wish: .init(phase: .explore, velocity: Point(0, 0, -0.1), turn: 1.5))
  #expect(wish.turn == 0 && wish.velocity.z < 0)
}

@Test func confidenceRetreatNeedsLiveLockAndAnUnbrokenSweep() {
  var guidance = VisualGuidance()
  var map = room()
  _ = guide(&guidance, map, centre)
  let p = centre + Point(0.7, 0, 0)
  #expect(guide(&guidance, map, p, confidence: 0.66).velocity.x < 0)
  #expect(guide(&guidance, map, p, confidence: 0.66, state: .weak).velocity == .zero)
  map.volume.mark(Key(Point(0.4, 1, 0)), solid: true)
  #expect(guide(&guidance, map, p, confidence: 0.66).velocity == .zero)
}

@Test func doorwayKeepsTheOldRoomUntilIndependentBearingsSpread() throws {
  var map = room()
  map.volume.mark(Key(Point(-0.64, 1, -0.48)), solid: true)
  map.volume.mark(Key(Point(0.64, 1, -0.48)), solid: true)
  let door = try #require(Passage.find(from: centre, along: Point(0, 0, -1), map: map.volume))
  #expect(door.needsBackView(at: centre, landmarks: LandmarkField(), lens: lens))
  #expect(!door.needsBackView(at: centre, landmarks: map.landmarks, lens: lens))
  map.landmarks = LandmarkField()
  var guidance = VisualGuidance()
  let wish = guide(
    &guidance, map, centre, wish: .init(phase: .explore, velocity: Point(0, 0, -0.3)))
  #expect(wish.velocity == .zero && abs(wish.turn) > 0.1)
}

@Test func turnsKeepParallaxPastTheFirstBaselineAndDoNotSnapTheGimbal() {
  var guidance = VisualGuidance()
  let map = room()
  _ = guide(&guidance, map, centre)
  let outward = guide(&guidance, map, centre + Point(0.35, 0, 0))
  let inward = guide(&guidance, map, centre + Point(0.7, 0, 0))
  #expect(outward.velocity.x > 0 && inward.velocity.x < 0)
  let angle = VisualGuidance.tilt(-0.78, from: 0, interval: 0.1, lens: lens)
  #expect((angle ?? 0) < 0 && abs(angle ?? 1) * lens.fy <= 0.04)
  _ = guide(&guidance, map, centre)
  let steady = guide(
    &guidance, map, centre, confidence: 0.7,
    wish: .init(phase: .turn, turn: -0.6, gimbalPitch: -0.45))
  #expect(steady.velocity == .zero && steady.gimbalPitch == 0)
}

@Test func observationsFromBeforeCrossingDoNotReleaseDoorway() {
  let door = Passage(centre: centre, forward: Point(0, 0, -1))
  var field = LandmarkField()
  for x in [-1.6, -0.6, 0.6, 1.6] {
    for y in [-0.85, 0, 0.85] {
      field.add(centre + Point(x, y, -2), from: centre + Point(0, 0, 0.5))
    }
  }
  #expect(door.needsBackView(at: centre, landmarks: field, lens: lens))
}
