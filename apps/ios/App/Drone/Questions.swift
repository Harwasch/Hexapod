import DroneKit
import DroneMission
import Foundation

/// A question on the screens, tied to the guard's own preview of exactly the outline shown.
struct FlightOffer: Sendable {
  let question: MissionQuestion
  /// Nil after landing: a yes then only sets up the next battery, which is confirmed again.
  let shown: ShownMission?
  let picture: CameraFrame?
}

/// Cuts the growing map into areas away from the flight's own actor, however long that takes.
actor AreaWatch {
  private var cutter = AreaDiscovery()
  private let profile: DroneProfile
  init(_ profile: DroneProfile) { self.profile = profile }

  struct Look: Sendable {
    let areas: [FoundArea]
    /// Seen, but this drone can't get in with the wind it has to allow for. Never asked about.
    let closed: [FoundArea]
  }

  func look(_ map: any MissionMap & Sendable, mission: Mission) -> Look {
    let scan = mission.scan.map(\.proposal)
    let step = map.step
    let cells = map.cells
    // The planned targets have no name in the map, so their coverage is read from its cells.
    let planned = scan.map { target -> FoundArea in
      var seen = 0.0
      var cost = 0.0
      var travel = Double.infinity
      var count = 0.0
      for cell in cells {
        let centre = PlanPoint((Double(cell.x) + 0.5) * step, (Double(cell.z) + 0.5) * step)
        guard target.depth(of: centre) >= 0,
          cell.lower < target.ceiling ?? .infinity, cell.upper > target.floor ?? -.infinity
        else { continue }
        count += 1
        seen += cell.coverage
        cost += cell.batteryPercent
        travel = min(travel, cell.travelPercent)
      }
      return FoundArea(
        area: target, kind: .room, coverage: count > 0 ? min(1, max(0, seen / count)) : 0,
        batteryPercent: min(100, max(0, count > 0 ? cost + travel : 0)),
        travelPercent: count > 0 ? min(100, max(0, travel)) : 0)
    }
    let known = Set(scan.map(\.id))
    let found = cutter.discover(
      map, mission: mission, halfExtents: profile.halfExtents, clearance: profile.clearance)
    return Look(areas: planned + found.filter { !known.contains($0.id) }, closed: cutter.closed)
  }
}

/// Everything about asking, with no clock, network or aircraft of its own.
struct FlightTalk: Sendable {
  private(set) var guide: MissionGuide
  private var events = MissionEvents()
  private var waiting = [String]()

  init(_ mission: Mission, _ profile: DroneProfile, property: [AreaProposal] = []) {
    guide = MissionGuide(
      mission: mission, halfExtents: profile.halfExtents, clearance: profile.clearance,
      property: property)
  }

  static func phase(_ stage: DroneStage) -> MissionGuide.Phase {
    switch stage {
    case .turn, .lock, .explore: .flying
    // A held drone may go on, so it is not landing yet. A question waits.
    case .lost, .held: .fault
    case .swap, .battery, .copy, .wifi, .done, .retry: .landed
    case .home, .low, .land, .stop, .obstructed, .reconnecting, .unresolved: .landing
    default: .takingOff
    }
  }

  /// The map keeps growing while a person decides. An open question keeps the outline they see, as
  /// long as all of it is still there. Otherwise it goes away and a later one asks again.
  private func steady(_ areas: [FoundArea]) -> [FoundArea] {
    guard let target = guide.question?.target else { return areas }
    return areas.map { $0.id == target.id && $0.area.covers(target.area) ? target : $0 }
  }

  /// Returns what to send to the guide on the server.
  mutating func update(
    _ stage: DroneStage, areas: [FoundArea], battery: Double, now: Double, online: Bool
  ) -> [MissionGuide.Request] {
    guide.update(
      phase: Self.phase(stage), areas: steady(areas), batteryPercent: battery, now: now)
    guard guide.phase == .flying else { return [] }
    var requests = [MissionGuide.Request]()
    for event in events.changes(areas, mission: guide.mission, now: now, batteryPercent: battery) {
      if case .adjacent(let id) = event {
        waiting.append(id)
      } else if let request = guide.observe(event, now: now, online: online) {
        requests.append(request)
      }
    }
    // The guide takes one matter at a time and a minute between questions, so the rest wait.
    for id in waiting where guide.pending == nil && guide.question == nil {
      let request = guide.observe(.adjacent(id), now: now, online: online, pictureID: "live")
      if let request { requests.append(request) }
      if request != nil || guide.question != nil { waiting.removeAll { $0 == id } }
    }
    return requests
  }

  mutating func tick(_ stage: DroneStage, now: Double) {
    guard Self.phase(stage) == guide.phase else { return }
    guide.tick(now: now)
  }

  mutating func receive(_ data: Data?, for id: UUID, now: Double) {
    guide.receive(data, for: id, now: now)
  }

  /// `confirmed` is the mission the guard returned for a yes in flight.
  mutating func press(_ answer: MissionAnswer, confirmed: Mission? = nil, now: Double) -> Bool {
    guide.personPressed(answer, confirmed: confirmed, now: now)
  }

  var finished: [String] {
    let missing = guide.plan.missing
    return guide.order.filter { !missing.contains($0) }
  }
}

/// The map and question as the web shows them.
struct FlightBoard: Encodable, Sendable, Equatable {
  struct Question: Encodable, Sendable, Equatable {
    let id, target: String
    let batteryPercent: Double
    /// Fixed when first shown, on the wall clock the server compares with.
    let expiresAt: String
  }
  var leg = 0
  var sequence = 0
  let scan, mayFly, avoid: [AreaProposal]
  let done: [String]
  let found: [AreaProposal]
  let question: Question?

  init(_ talk: FlightTalk, areas: [FoundArea], question: Question?) {
    let mission = talk.guide.mission
    scan = mission.scan.map(\.proposal)
    mayFly = mission.mayFly.map(\.proposal)
    avoid = mission.avoid.map(\.proposal)
    done = talk.finished
    let taken = Set((scan + mayFly + avoid).map(\.id))
    var list = areas.map(\.area).filter { !taken.contains($0.id) }
    if let target = talk.guide.question?.target.area, question != nil {
      list = [target] + list.filter { $0.id != target.id }
    }
    found = Array(list.prefix(64))
    self.question = question
  }
}

/// The owner's tap on the web, with the outline their page showed. It counts as a press only after
/// the phone has checked it against its own open question.
struct WebAnswer: Codable, Sendable, Equatable {
  let leg: Int
  let questionId: String
  let choice: MissionAnswer.Choice
  let shown: AreaProposal

  struct Board: Decodable { let answer: WebAnswer? }
}
