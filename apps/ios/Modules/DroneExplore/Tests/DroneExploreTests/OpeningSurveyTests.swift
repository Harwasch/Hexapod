import DroneKit
import DroneMission
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

/// Pinhole ray casts into seeded rooms. The independent range sensor
/// returns the pane even when visual depth reconstructs a virtual room.
private enum World: CaseIterable, Sendable {
  case open, closed, glass, mirror, window, cupboards, plain, picture, unknown, two, gate, land,
    uniform
  var kind: SeenOpening.Kind {
    switch self {
    case .gate: .gate
    case .land, .uniform: .land
    default: .door
    }
  }

  func scene(_ seed: Int, eye: Double, at t: Double) -> (DepthView, CameraFrame) {
    let w = 160
    let h = 120
    let lens = Lens(fx: 0.46, fy: 0.65, cx: 0.5, cy: 0.5, calibrated: true)
    let position = SIMD3(eye, 1, 2.0 + Double(seed % 4) * 0.09)
    let pose = Pose(position: position, rotation: [0, 0, 0, 1])
    let width = 0.84 + Double(seed % 3) * 0.06
    var depth = [Float]()
    var ranges = [Float]()
    var pixels = [UInt8]()
    for j in 0..<h {
      for i in 0..<w {
        let dx = ((Double(i) + 0.5) / Double(w) - 0.5) / lens.fx
        let dy = (0.5 - (Double(j) + 0.5) / Double(h)) / lens.fy
        let x = eye + dx * position.z
        let y = 1 + dy * position.z
        let gap = self == .two ? abs(abs(x) - 1) < width / 2 : abs(x) < width / 2
        let field = self == .land || self == .uniform
        // Same aperture at eye height, but cupboards have open air above
        // them. A hand-drawn division in an empty room has no jambs at all.
        let opening =
          field || self == .plain || (self == .cupboards && y > 1.9)
          || (gap && y > 0 && y < 2.12)
        let opaque = self == .closed || self == .picture || (self == .window && y < 0.85)
        let plane = position.z
        let ground = dy < 0 ? -1 / dy : Double.infinity
        let distance = min(ground, opening && !opaque ? plane + 4 : plane)
        let obstacle = self == .mirror || self == .glass
        ranges.append(Float(self == .unknown ? 0 : obstacle ? min(plane, distance) : distance))
        depth.append(Float(distance))
        let bright = self == .land ? distance > plane : !field && (gap || self == .picture)
        pixels.append(bright ? 190 : 62)
      }
    }
    var d = DepthView(
      time: t, width: w, height: h, metres: depth, lens: lens,
      camera: pose, relativeError: 0.005)
    d.positionBound = 0.01
    d.clearRanges = ClearRanges(metres: ranges, confidence: Array(repeating: 0.97, count: w * h))
    return (d, CameraFrame(time: t, width: w, height: h, luma: pixels, lens: lens))
  }
}

private let room = AreaProposal(
  id: "home", name: "Room", source: .spin,
  outline: [[-4, 0], [4, 0], [4, 4], [-4, 4]], error: 0.02)
private let held = room.confirmedByPersonPress(shown: room, at: 0)!
private let plan = Mission(scan: [held], mayFly: [held], heightLimit: 2.6)

private func observe(
  _ survey: inout OpeningSurvey, _ world: World, _ seed: Int,
  _ eye: Double, _ now: Double
) -> [SeenOpening] {
  let (d, p) = world.scene(seed, eye: eye, at: now)
  return survey.observe(
    d, picture: p, mission: plan, floor: 0, kind: world.kind, profile: SimulatedWorld.profile,
    now: now)
}

@Test(arguments: World.allCases) private func openingSurveySeeded(world: World) throws {
  for seed in [31, 52, 73] {
    var survey = OpeningSurvey()
    #expect(observe(&survey, world, seed, -0.2, 1).isEmpty)
    #expect(observe(&survey, world, seed, -0.2, 1.5).isEmpty)
    let views = observe(&survey, world, seed, 0.2, 2)
    let count = world == .two ? 2 : [.open, .gate, .land].contains(world) ? 1 : 0
    #expect(views.count == count)
    #expect(Set(views.map(\.target.id)).count == count)
    var guide = MissionGuide(mission: plan, halfExtents: [0.12, 0.06, 0.12], surveyOpenings: true)
    guide.update(phase: .flying, areas: [], batteryPercent: 60, now: 2)
    guide.observeOpenings(views, now: 2)
    #expect((guide.question != nil) == (count > 0))
    #expect(guide.mission == plan)
    if let q = guide.question {
      #expect(q.pictureID == "2000")
      #expect(guide.opening?.picture == world.scene(seed, eye: 0.2, at: 2).1)
      #expect(
        guide.answerOpening(
          MissionAnswer(questionID: q.id, choice: .notNow),
          shown: q.target.area, pictureMs: 2000, now: 2.1) == true)
      _ = observe(&survey, world, seed, -0.2, 62)
      let again = observe(&survey, world, seed, 0.2, 63)
      guide.observeOpenings(again, now: 63)
      #expect((guide.question != nil) == (count == 2))
      #expect(guide.question?.target.id != q.target.id)
    }
  }
}

@Test private func openingSurveyRequiresIndependentAndFreshViews() {
  var survey = OpeningSurvey()
  #expect(observe(&survey, .open, 31, -0.2, 3).isEmpty)
  #expect(observe(&survey, .open, 31, 0.2, 2).isEmpty)
  let (depth, photo) = World.open.scene(31, eye: 0.2, at: 4)
  for edit in 0...7 {
    var copy = survey
    var d = depth
    var p = photo
    switch edit {
    case 0: d.clearRanges = nil
    case 1: d.relativeError = .nan
    case 2: d.positionBound = nil
    case 3: d.camera.position.x = .nan
    case 4: p.time = 3.9
    case 5: p.luma = []
    case 6: d.width = .max
    default: d.clearRanges?.confidence = Array(repeating: .nan, count: d.metres.count)
    }
    #expect(
      copy.observe(
        d, picture: p, mission: plan, floor: 0, kind: .door, profile: SimulatedWorld.profile, now: 4
      )
      .isEmpty)
  }
  #expect(
    survey.observe(
      depth, picture: photo, mission: plan, floor: 0, kind: .door, profile: SimulatedWorld.profile,
      now: 5
    ).isEmpty)
}

@Test(arguments: [1, 3, 5]) func openingSurveyInRenderedHome(_ home: Int) throws {
  let world = SimulatedWorld(home: home, seed: 782)
  let door = try #require(world.doorway)
  let edge = door.z
  let draft = AreaProposal(
    id: "inside", name: "Studio", source: .spin,
    outline: [[-2, edge], [2, edge], [2, 2], [-2, 2]], error: 0.03)
  let room = try #require(draft.confirmedByPersonPress(shown: draft, at: 0))
  let mission = Mission(scan: [room], mayFly: [room], heightLimit: 2.6)
  func frame(_ x: Double, _ time: Double) -> SpinScan.Keyframe {
    let pose = SimulatedWorld.pose(at: [x, 1, edge + 2.4], yaw: 0)
    return world.render(camera: pose, width: 320, height: 180, time: time, rgb: false)
  }
  let handheld = SpinScan(
    vertices: [], triangles: [], keyframes: [frame(0, 0)], launch: world.launch)
  var survey = OpeningSurvey(spin: handheld, registrationBound: 0.02)
  let a = frame(-0.22, 1)
  let b = frame(0.22, 2)
  let first = survey.observe(
    a.depth, picture: a.picture, mission: mission, floor: 0, kind: .door,
    profile: SimulatedWorld.profile, now: 1)
  #expect(first.isEmpty)
  let views = survey.observe(
    b.depth, picture: b.picture, mission: mission, floor: 0, kind: .door,
    profile: SimulatedWorld.profile, now: 2)
  #expect(views.count == (home == 3 ? 0 : 1))
}

private struct Travel: FreeSpace {
  let clear: Bool
  var ceiling: Double? { 3 }
  func freeTravel(
    from: SIMD3<Double>, along: SIMD3<Double>, halfExtents: SIMD3<Double>, limit: Double
  ) -> Double {
    clear ? limit : 0
  }
}

@Test private func openingSurveyOnlySuggestsACheapMeasuredSideStep() throws {
  var survey = OpeningSurvey()
  _ = observe(&survey, .open, 31, -0.2, 1)
  let p = World.open.scene(31, eye: -0.2, at: 1).0.camera.position
  func station(_ budget: Double, _ clear: Bool, _ now: Double) -> SIMD3<Double>? {
    survey.secondLook(
      from: p, mission: plan, space: Travel(clear: clear),
      halfExtents: [0.12, 0.06, 0.12], spareSeconds: budget, now: now)
  }
  #expect(station(30, true, 1) != nil)
  #expect(station(5, true, 1) == nil)
  #expect(station(30, false, 1) == nil)
  #expect(station(30, true, 3) == nil)
  let views = observe(&survey, .open, 31, 0.2, 2)
  let proposal = try #require(views.first?.target.area)
  let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 3))
  let updated = Mission(scan: [held, area], mayFly: [held, area], heightLimit: 2.6)
  let actual = Passage(centre: [0, 1, 0], forward: [0, 0, -1])
  let other = Passage(centre: [1, 1, 0], forward: [0, 0, -1])
  #expect(actual.addition(in: plan) == nil)
  #expect(actual.addition(in: updated)?.id == area.id)
  #expect(other.addition(in: updated) == nil)
}

@Test private func openingSurveySpinVetoesFalseDepthAndKeepsVerticalLimits() {
  let bounded = AreaProposal(
    id: "home", name: "Room", source: .spin, outline: room.outline, error: 0.03,
    floor: 0, ceiling: 2.0)
  let confirmed = bounded.confirmedByPersonPress(shown: bounded, at: 0)!
  let mission = Mission(scan: [confirmed], mayFly: [confirmed], heightLimit: 2.0)
  for world in [World.open, .glass, .mirror, .closed, .unknown] {
    let (raw, photo) = world.scene(31, eye: 0, at: 0)
    var depth = raw
    if world == .unknown { depth.metres = Array(repeating: 0, count: raw.metres.count) }
    if world == .open {
      // Like extended spins, parallax fills holes beyond the LiDAR range.
      for i in depth.metres.indices {
        if depth.metres[i] > 5 { depth.metres[i] = 0 } else { depth.clearRanges?.metres[i] = 0 }
      }
    }
    let spin = SpinScan(
      vertices: [], triangles: [], keyframes: [.init(picture: photo, depth: depth)],
      launch: depth.camera)
    var survey = OpeningSurvey(spin: spin, registrationBound: 0.02)
    for t in [1.0, 2.0] {
      var (d, p) = World.open.scene(31, eye: t == 1 ? -0.2 : 0.2, at: t)
      d.clearRanges = nil
      let views = survey.observe(
        d, picture: p, mission: mission, floor: 0, kind: .door, profile: SimulatedWorld.profile,
        now: t)
      #expect(views.count == (world == .open && t == 2 ? 1 : 0))
      if let area = views.first?.target.area {
        #expect((area.floor ?? 0) > area.error + bounded.error)
        #expect((area.ceiling ?? 2) < 2 - area.error - bounded.error)
      }
    }
  }
}

@Test(arguments: [-0.5, 0.5, 0.0, 1.7])
func openingSurveyUsesTheWallInsteadOfTheDrawing(_ offset: Double) throws {
  // Positive z stops short of the wall. Rotate the third drawing by 5°
  // around a corner so its near edge misses the door in both angle and range.
  let angle = offset == 0 ? Double.pi / 36 : 0
  let ring = room.outline.map { p -> Flat in
    let x = p.x + 4
    return [x * cos(angle) - p.y * sin(angle) - 4, x * sin(angle) + p.y * cos(angle) + offset]
  }
  let drawn = AreaProposal(
    id: "drawn", name: "Front", source: .drawn,
    outline: ring, error: 0.08)
  let front = try #require(drawn.confirmedByPersonPress(shown: drawn, at: 0))
  let mission = Mission(scan: [front], mayFly: [front], heightLimit: 2.6)
  for world in [World.open, .closed, .window, .cupboards, .plain, .glass, .mirror] {
    var guide = MissionGuide(
      mission: mission, halfExtents: [0.12, 0.06, 0.12], surveyOpenings: true)
    var survey = OpeningSurvey()
    for t in [1.0, 2.0] {
      let (d, p) = world.scene(31, eye: t == 1 ? -0.2 : 0.2, at: t)
      let seen = survey.observe(
        d, picture: p, mission: mission, floor: 0,
        kind: .door, profile: SimulatedWorld.profile, now: t)
      guide.update(phase: .flying, areas: [], batteryPercent: 70, now: t)
      guide.observeOpenings(seen, now: t)
      if world != .open || t == 1 {
        #expect(seen.isEmpty)
        #expect(guide.question == nil)
      }
    }
    guard world == .open else { continue }
    let opening = try #require(guide.opening)
    let q = try #require(guide.question)
    #expect(abs(opening.centre.z) < 0.03)
    #expect(abs(opening.outward.x) < 0.03)
    #expect(guide.explorationMission?.mayFly == [front])
    let shown = q.target.area
    let signed = try #require(shown.confirmedByPersonPress(shown: shown, at: 3))
    #expect(signed.includes([0, 1, -0.8]))
    if offset > 0 {
      #expect(!mission.allows([0, 1, 0], halfExtents: .zero))
      #expect(signed.includes([0, 1, offset / 2]))
      #expect(signed.includes([0, 1, offset + 0.12]))
    }
    let yes = MissionAnswer(questionID: q.id, choice: .scan)
    let different = AreaProposal(
      id: shown.id, name: shown.name, source: .found,
      outline: [[-1, -1], [1, -1], [1, 0], [-1, 0]], error: shown.error,
      floor: shown.floor, ceiling: shown.ceiling)
    let changed = guide.answerOpening(yes, shown: different, pictureMs: 2000, now: 3)
    #expect(!changed)
    let accepted = guide.answerOpening(yes, shown: shown, pictureMs: 2000, now: 3)
    #expect(accepted)
    #expect(guide.requests.first?.target.area == shown && guide.mission == mission)
  }
}
