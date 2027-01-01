import DroneExplore
import DroneKit
import DroneMission
import Foundation

/// The simulated person's drawn outline, independent of both the pilot
/// and the opening detector. In these rectangular fixtures the surveyed
/// room ends at the near face of the dividing wall.
extension Site {
  var startingRoom: AreaProposal {
    let outline = lot.outline.map { point in
      SIMD2(point.x, max(point.y, world.doorway?.z ?? point.y))
    }
    return AreaProposal(
      id: "start-room", name: "Room", source: .drawn, outline: outline,
      error: lot.error)
  }
}

enum OwnerChoice: String {
  case yes, no, none
  case late = "late-yes"

  // Scripted reply times on the simulated clock. Silence is never a tap.
  static let lifetime = 30.0
  func press(asked: Double, now: Double) -> MissionAnswer.Choice? {
    guard asked.isFinite, now.isFinite, now >= asked else { return nil }
    switch self {
    case .none: return nil
    case .late: return now - asked >= Self.lifetime + 0.25 ? .scan : nil
    case .yes, .no: return now - asked >= 2 ? (self == .yes ? .scan : .notNow) : nil
    }
  }
}

#if SORTIE_OPENINGS
  /// E's actual guide receives only paired picture/depth observations. This
  /// harness plays the local person's choices. It has no aircraft reference.
  final class RoomOwner {
    struct Card {
      let index: Int
      let question: MissionQuestion
      let picture: Int
      let choice: OwnerChoice
      let ticket: MissionPreview
      var sent = false
      var installed = false
      var finished = false
    }
    struct Event: Encodable {
      let i, door, pictureMs: Int
      let action, area: String
      let outline: [SIMD2<Double>]?
      let expires: Double?
    }

    private let stream: FileHandle
    private let choices: [OwnerChoice]
    private let property: [AreaProposal]
    private let h: P
    private var survey: OpeningSurvey
    private var guide: MissionGuide
    private var cards = [Card]()
    private var changed: Mission?
    private let encoder = JSONEncoder()

    init(
      script: String, mission: Mission, spin: SpinScan, lot: AreaProposal,
      profile: DroneProfile, directory: String, throughDoorways: Bool
    ) throws {
      let answers = script.components(separatedBy: ",")
      choices = answers.compactMap(OwnerChoice.init(rawValue:))
      let file = directory + "/doors.jsonl"
      let bounds = spin.keyframes.compactMap { $0.depth.positionBound }
      guard choices.count == answers.count, bounds.count == spin.keyframes.count,
        bounds.allSatisfy({ $0.isFinite && $0 >= 0 }), let bound = bounds.max(),
        FileManager.default.createFile(atPath: file, contents: nil)
      else { throw DroneFailure.refused("Missing owner script or registered spin") }
      stream = try FileHandle(forWritingTo: URL(fileURLWithPath: file))
      property = [lot]
      h = profile.halfExtents
      survey = OpeningSurvey(spin: spin, registrationBound: bound)
      guide = MissionGuide(
        mission: mission, halfExtents: h, property: property, surveyOpenings: throughDoorways)
      encoder.outputFormatting = .sortedKeys
    }

    func takeMission() -> Mission? {
      defer { changed = nil }
      return changed
    }

    private func log(_ tick: Int, _ action: String, _ card: Card) throws {
      let event = Event(
        i: tick, door: card.index + 1, pictureMs: card.picture, action: action,
        area: card.question.target.id,
        outline: action == "ask" ? card.question.target.area.outline : nil,
        expires: action == "ask" ? card.question.askedAt + OwnerChoice.lifetime : nil)
      var data = try encoder.encode(event)
      data.append(10)
      try stream.write(contentsOf: data)
    }

    private func show(_ tick: Int, now: Double, core: inout FlightGuardCore) throws {
      guard let q = guide.question, let view = guide.opening,
        !cards.contains(where: { $0.question.id == q.id }),
        let approved = core.mission,
        let ticket = core.previewMission(approved.proposingAddition(q.target.area), at: now)
      else { return }
      let n = cards.count
      let card = Card(
        index: n, question: q, picture: view.pictureMs,
        choice: n < choices.count ? choices[n] : .none, ticket: ticket)
      cards.append(card)
      try log(tick, "ask", card)
    }

    private func refuse(_ n: Int, _ tick: Int, core: inout FlightGuardCore) throws {
      let card = cards[n]
      if card.installed { core.withdrawArea(card.question.target.id) }
      guide.cannotFit(card.question.id)
      cards[n].finished = true
      try log(tick, "cantFit", card)
    }

    private func press(
      _ n: Int, _ tick: Int, now: Double, core: inout FlightGuardCore, controls: MissionControls
    ) throws {
      let card = cards[n]
      let q = card.question
      guard !card.sent, let choice = card.choice.press(asked: q.askedAt, now: now) else { return }
      cards[n].sent = true
      let answer = MissionAnswer(questionID: q.id, choice: choice)
      let shown = q.target.area
      let accepted = guide.answerOpening(answer, shown: shown, pictureMs: card.picture, now: now)
      let action = choice == .scan ? "yes" : "no"
      try log(tick, accepted ? action : "rejected-" + action, card)
      guard accepted, choice == .scan else {
        cards[n].finished = true
        return
      }
      guard guide.phase == .flying, card.choice == .yes,
        let approved = core.mission, approved.canPropose(shown, halfExtents: h, property: property),
        let confirmed = core.confirmByPersonPress(
          card.ticket, current: approved.proposingAddition(shown), using: controls, at: now)
      else {
        try refuse(n, tick, core: &core)
        return
      }
      guard guide.installOpening(q.id, confirmed: confirmed, now: now),
        let mission = guide.explorationMission
      else {
        core.withdrawArea(shown.id)
        try refuse(n, tick, core: &core)
        return
      }
      cards[n].installed = true
      changed = mission
      try log(tick, "install", card)
    }

    func update(
      _ tick: Int, input: GuardInputs, frame: CameraFrame?, depth: DepthView?,
      decision: FlightGuardCore.Decision, landed: Bool, explorer: isolated DroneExplorer,
      core: inout FlightGuardCore, controls: MissionControls
    ) throws {
      let now = input.now
      let pose = input.pose
      let telemetry = input.telemetry
      let phase: MissionGuide.Phase
      if landed {
        phase = .landed
      } else if decision.landing || telemetry.flight == .landing {
        phase = .landing
      } else if telemetry.flight != .flying {
        phase = .takingOff
      } else if pose.usableLock && (0...0.5).contains(now - pose.time)
        && (0...0.5).contains(now - telemetry.receivedAt)
      {
        phase = .flying
      } else {
        phase = .fault
      }
      var spare = 0.0
      if case .seconds(let seconds) = input.budget, seconds.isFinite, seconds >= 0 {
        spare = max(
          0, (telemetry.batteryPercent ?? 0) - 20 - 100 * seconds / input.profile.flightSeconds)
      }
      guide.update(phase: phase, areas: [], batteryPercent: spare, now: now)
      if phase == .flying, let frame, let depth, let p = pose.body?.position,
        let ground = input.map.ground(at: [p.x, p.z]), ground.height.isFinite
      {
        // Assume one extra minute of room survey. This is a question price,
        // never the guard's live return budget or permission to move.
        let views = survey.observe(
          depth, picture: frame, mission: guide.mission, floor: ground.height,
          kind: .door, batteryPercent: 6000 / input.profile.flightSeconds, now: now)
        guide.observeOpenings(views, now: now)
        try show(tick, now: now, core: &core)
      }
      for n in cards.indices where !cards[n].finished {
        try press(n, tick, now: now, core: &core, controls: controls)
        if cards[n].installed && explorer.refusedOpenings.contains(cards[n].question.target.id) {
          try refuse(n, tick, core: &core)
        }
      }
      if phase == .flying, frame?.time == pose.time { guide.checkEntry(pose, now: now) }
      for n in cards.indices where cards[n].installed && !cards[n].finished {
        let card = cards[n]
        if guide.requests.contains(where: {
          $0.target.id == card.question.target.id && $0.state == .entered
        }) {
          cards[n].finished = true
          try log(tick, "entered", card)
        }
      }
    }
  }
#endif
