import DroneKit
import DroneMission
import Testing

private let room = press(
  AreaProposal(
    id: "studio", name: "Studio", source: .spin,
    outline: [[-4, -4], [4, -4], [4, 0], [-4, 0]], error: 0.02))
private let m = Mission(scan: [room], mayFly: [room], heightLimit: 3)
private let box = SIMD3<Double>(0.12, 0.06, 0.12)
private func look(_ x: Double = 0, time: Double = 1, half: Double = 0.4, id: String = "A")
  -> SeenOpening
{
  let target = AreaProposal(
    id: id, name: "Room", source: .found,
    outline: [[x - half, -2], [x + half, -2], [x + half, 2], [x - half, 2]], error: 0.04,
    floor: 0.05, ceiling: 2.3)
  let frame = CameraFrame(
    time: time, width: 16, height: 16, luma: Array(repeating: 80, count: 256),
    lens: Lens(fx: 1, fy: 1, cx: 0.5, cy: 0.5, calibrated: true))
  return SeenOpening(
    kind: .door, centre: [x, 1, 0], outward: [0, 1],
    target: FoundArea(area: target, kind: .doorway, coverage: 0, batteryPercent: 4),
    picture: frame)!
}
private func ask(_ view: SeenOpening = look()) -> MissionGuide {
  var guide = MissionGuide(mission: m, halfExtents: box, surveyOpenings: true)
  guide.update(phase: .flying, areas: [], batteryPercent: 60, now: 1)
  guide.observeOpenings([view], now: 1)
  return guide
}
private func decision(_ id: String, _ choice: MissionAnswer.Choice = .scan) -> MissionAnswer {
  MissionAnswer(questionID: id, choice: choice)
}
private func confirmed(_ target: AreaProposal, at time: Double = 2) -> Mission {
  let extra = target.confirmedByPersonPress(shown: target, at: time)!
  return Mission(scan: [room, extra], mayFly: [room, extra], heightLimit: 3)
}

@Test func openingYesIsNotProof() throws {
  var guide = ask()
  let q = try #require(guide.question)
  let shown = q.target.area
  #expect(!m.canPropose(shown, halfExtents: box))
  #expect(guide.explorationMission?.scan == [room])
  #expect(guide.personPressed(decision(q.id), confirmed: confirmed(shown), now: 2) == false)
  #expect(guide.answerOpening(decision(q.id), shown: shown, pictureMs: 999, now: 2) == false)
  #expect(guide.answerOpening(decision("forged"), shown: shown, pictureMs: 1000, now: 2) == false)
  #expect(
    guide.answerOpening(decision(q.id), shown: look(1).target.area, pictureMs: 1000, now: 2)
      == false)
  #expect(guide.requests.isEmpty)
  #expect(guide.answerOpening(decision(q.id), shown: shown, pictureMs: 1000, now: 2) == true)
  #expect(guide.answerOpening(decision(q.id), shown: shown, pictureMs: 1000, now: 2) == false)
  #expect(guide.installOpening(q.id, confirmed: confirmed(shown), now: 2) == false)
  #expect(guide.mission == m && guide.requests.map(\.state) == [.waiting])
  #expect(guide.cannotFit(q.id) == true)
  #expect(guide.cannotFit(q.id) == false)
  #expect(guide.leftOver.isEmpty && guide.explorationMission?.scan == [room])
  guide.update(phase: .landed, areas: [], batteryPercent: 0, now: 68)
  #expect(guide.leftOver.map(\.target.area) == [shown])
  #expect(guide.plan.missing.contains("A") && !guide.plan.next.contains("A"))
  #expect(guide.question == nil)
}

@Test func openingNoOrNoAnswer() throws {
  for choice: MissionAnswer.Choice? in [.notNow, .dontAsk, nil] {
    var guide = ask()
    let q = try #require(guide.question)
    if let choice {
      #expect(
        guide.answerOpening(decision(q.id, choice), shown: q.target.area, pictureMs: 1000, now: 2)
          == true)
    }
    guide.tick(now: 31)
    #expect(
      guide.answerOpening(decision(q.id), shown: q.target.area, pictureMs: 1000, now: 31) == false)
    guide.observeOpenings([look(0.02, time: 62, id: "renamed")], now: 62)
    #expect(guide.question == nil && guide.requests.isEmpty && guide.mission == m)
    guide.update(phase: .landed, areas: [q.target], batteryPercent: 0, now: 80)
    #expect(guide.question == nil && guide.leftOver.isEmpty)
  }
}

@Test func openingStaleLandingAndDoorSwap() throws {
  var guide = ask()
  let q = try #require(guide.question)
  for t in [Double.nan, -1, 0.9, 31] {
    var original = guide
    #expect(
      original.answerOpening(decision(q.id), shown: q.target.area, pictureMs: 1000, now: t) == false
    )
  }
  var landing = guide
  landing.update(phase: .landing, areas: [], batteryPercent: 60, now: 2)
  #expect(
    landing.answerOpening(decision(q.id), shown: q.target.area, pictureMs: 1000, now: 2) == false)
  guide.observeOpenings([look(2, time: 3, id: "B")], now: 3)
  #expect(
    guide.answerOpening(decision(q.id), shown: q.target.area, pictureMs: 1000, now: 3) == false)
  guide.observeOpenings([look(2, time: 61, id: "B")], now: 61)
  #expect(guide.question?.target.id == "B")
  #expect(
    guide.answerOpening(decision(q.id), shown: q.target.area, pictureMs: 1000, now: 62) == false)
}

@Test func openingRequiresExplicitYesAndActualEntry() throws {
  var guide = ask(look(half: 1.25))
  let q = try #require(guide.question)
  let shown = q.target.area
  let accepted = confirmed(shown)
  #expect(guide.installOpening(q.id, confirmed: accepted, now: 2) == false)
  #expect(guide.answerOpening(decision(q.id), shown: shown, pictureMs: 1000, now: 2) == true)
  #expect(guide.installOpening(q.id, confirmed: confirmed(shown, at: 1), now: 2) == false)
  #expect(guide.installOpening(q.id, confirmed: confirmed(look(1).target.area), now: 2) == false)
  #expect(guide.installOpening(q.id, confirmed: accepted, now: 2) == true)
  #expect(guide.mission == accepted && guide.requests.first?.state == .waiting)
  var refused = guide
  #expect(refused.cannotFit(q.id) == true)
  #expect(refused.explorationMission?.mayFly == [room])
  refused.update(phase: .landed, areas: [], batteryPercent: 0, now: 4)
  #expect(refused.leftOver.map(\.target.area) == [shown])
  #expect(!refused.plan.next.contains(shown.id))
  func lock(_ z: Double) -> PoseEstimate {
    PoseEstimate(
      time: 100, state: .locked, body: Pose(position: [0, 1, z], rotation: [0, 0, 0, 1]),
      error: 0.01, confidence: 1)
  }
  guide.checkEntry(lock(-1), now: 100)
  #expect(guide.requests.first?.state == .waiting)
  guide.checkEntry(lock(1), now: 100)
  #expect(guide.requests.first?.state == .entered)
  #expect(guide.cannotFit(q.id) == false)
}

@Test func openingCannotBeRevivedByASwapOrDelayedInstallation() throws {
  var guide = ask(look(half: 1.25))
  let q = try #require(guide.question)
  let accepted = guide.answerOpening(decision(q.id), shown: q.target.area, pictureMs: 1000, now: 2)
  #expect(accepted)
  let late = guide.installOpening(q.id, confirmed: confirmed(q.target.area), now: 31)
  #expect(!late && guide.mission == m)
  var resumed = MissionGuide(
    mission: m, halfExtents: box, surveyOpenings: true, previouslyAsked: guide.askedThresholds)
  resumed.update(phase: .flying, areas: [q.target], batteryPercent: 70, now: 100)
  resumed.observeOpenings([look(time: 100, half: 1.25, id: "new")], now: 100)
  resumed.observe(.adjacent(q.target.id), now: 100, online: false)
  #expect(resumed.question == nil && resumed.requests.isEmpty)
}

@Test func openingPropertyAndAvoidStillApply() {
  let view = look()
  let lot = AreaProposal(
    id: "lot", name: "Land", source: .parcel,
    outline: [[-5, -5], [5, -5], [5, 1], [-5, 1]], error: 0.1)
  for mission in [
    Mission(scan: [room], mayFly: [room], heightLimit: 1.9),
    Mission(scan: [room, press(lot)], mayFly: [room], heightLimit: 3),
    Mission(scan: [room], mayFly: [room], avoid: [press(lot)], heightLimit: 3),
  ] {
    var guide = MissionGuide(mission: mission, halfExtents: box, surveyOpenings: true)
    guide.update(phase: .flying, areas: [], batteryPercent: 60, now: 1)
    guide.observeOpenings([view], now: 1)
    #expect(guide.question == nil)
  }
}

@Test func openingAndPlainGroundShareOneQuestionAndOneHistory() throws {
  for kind: FoundArea.Kind in [.room, .ground] {
    var guide = ask()
    let door = try #require(guide.question)
    let other = look(2, half: 1, id: "field").target.area
    let field = FoundArea(area: other, kind: kind, coverage: 0, batteryPercent: 5)
    guide.update(phase: .flying, areas: [field], batteryPercent: 60, now: 2)
    guide.observe(.adjacent(field.id), now: 2, online: false)
    #expect(guide.question == door)
    let no = guide.answerOpening(
      decision(door.id, .notNow), shown: door.target.area,
      pictureMs: 1000, now: 3)
    #expect(no)
    guide.update(phase: .flying, areas: [field], batteryPercent: 60, now: 61)
    let plain = try #require(guide.question)
    #expect(guide.opening == nil && plain.target == field)
    let declined = guide.personPressed(decision(plain.id, .notNow), now: 62)
    #expect(declined)
    guide.observeOpenings([look(2, time: 123, half: 1, id: "otherID")], now: 123)
    #expect(guide.question == nil)
    let alias = FoundArea(
      area: look(0, half: 0.4, id: "alsoA").target.area,
      kind: kind, coverage: 0, batteryPercent: 4)
    guide.update(phase: .flying, areas: [alias], batteryPercent: 60, now: 124)
    guide.observe(.adjacent(alias.id), now: 124, online: false)
    #expect(guide.question == nil)
  }
}

@Test func openingSurveyStillAsksOrdinaryQuestionsOffline() throws {
  let patch = look(1, half: 1, id: "meadow").target.area
  for kind: FoundArea.Kind in [.ground, .room, .gate, .doorway, .gap] {
    let target = FoundArea(area: patch, kind: kind, coverage: 0, batteryPercent: 4)
    var guide = MissionGuide(mission: m, halfExtents: box, surveyOpenings: true)
    guide.update(phase: .flying, areas: [target], batteryPercent: 60, now: 1)
    guide.observe(.adjacent(target.id), now: 1, online: false)
    #expect((guide.question != nil) == (kind == .ground || kind == .room))
    guide.tick(now: 40)
    guide.update(phase: .landed, areas: [target], batteryPercent: 60, now: 80)
    #expect(guide.question == nil)
  }
}
