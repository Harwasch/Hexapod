import DroneKit
import DroneMission
import Foundation

/// A question on the screens, tied to the guard's own preview of exactly the outline shown.
struct FlightOffer: Sendable {
  let question: MissionQuestion
  /// Nil after landing: a yes then only sets up the next battery, which is confirmed again.
  let shown: ShownMission?
  let picture: CameraFrame?
  /// The way into another room, seen but not proved. Its yes is a wish, and takes its own path.
  var door: DoorOffer?
  var text: String { door?.text ?? question.text }
}

struct DoorOffer: Sendable, Equatable {
  let kind: SeenOpening.Kind
  let text: String
  /// Names the one picture the person sees. A yes with any other counts for nothing.
  let pictureMs: Int
}

/// What became of a yes, over the flight. Short, because the scan simply goes on.
struct DoorNote: Sendable, Equatable {
  let kind: SeenOpening.Kind
  var fits = true
  var text: String {
    if fits { return "Waiting" }
    return switch kind {
    case .door: "Can’t fit through this door"
    case .gate: "Can’t fit through this gate"
    case .land: "Can’t reach this area"
    }
  }
}

/// A place a person said yes to and the drone never got into.
struct LeftOver: Sendable, Equatable {
  let name: String
  let kind: SeenOpening.Kind
}

/// One picture with its measured depth. By reference for the reason given at Observation.
final class DoorFrame: Sendable {
  let depth: DepthView
  let picture: CameraFrame
  let mission: Mission
  let profile: DroneProfile
  let floor, now: Double
  init(
    _ depth: DepthView, _ picture: CameraFrame, _ mission: Mission, floor: Double,
    profile: DroneProfile, now: Double
  ) {
    (self.depth, self.picture, self.mission) = (depth, picture, mission)
    (self.profile, self.floor, self.now) = (profile, floor, now)
  }
}

/// Looks for open doors, away from the flight. One per spin, kept over a battery swap, so a door
/// keeps its name. A host without a measured second witness has none, and then no door is asked about.
protocol DoorWatch: Sendable {
  func look(_ frame: DoorFrame) async -> [SeenOpening]
}

/// The explorer's word that it tried an added area and could not get in.
protocol OpeningRefusals: Sendable {
  var refusedOpenings: Set<String> { get async }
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
  private var adjacent = [String]()

  init(
    _ mission: Mission, _ profile: DroneProfile, property: [AreaProposal] = [], doors: Bool = false,
    asked: [World] = [], offered: [AreaProposal] = []
  ) {
    guide = MissionGuide(
      mission: mission, halfExtents: profile.halfExtents, clearance: profile.clearance,
      property: property, surveyOpenings: doors, previouslyAsked: asked,
      previouslyOffered: offered)
    (halfExtents, clearance, self.property) = (profile.halfExtents, profile.clearance, property)
  }
  private let halfExtents: World
  private let clearance: Double
  private let property: [AreaProposal]

  static func phase(_ stage: DroneStage) -> MissionGuide.Phase {
    switch stage {
    case .turn, .lock, .explore, .paused: .flying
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
        // A way through a wall needs the door survey's picture. The map alone can't tell glass.
        switch areas.first(where: { $0.id == id })?.kind {
        case .doorway, .gate, .gap: break
        default: adjacent.append(id)
        }
      } else if let request = guide.observe(event, now: now, online: online) {
        requests.append(request)
      }
    }
    // The guide takes one matter at a time and a minute between questions, so the rest wait.
    for id in adjacent where guide.pending == nil && guide.question == nil {
      let request = guide.observe(.adjacent(id), now: now, online: online, pictureID: "live")
      if let request { requests.append(request) }
      if request != nil || guide.question != nil { adjacent.removeAll { $0 == id } }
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

  // MARK: Doors

  /// Another door coming into view doesn't take an open question away: the person is looking at the
  /// picture of the first one, and only that picture's answer counts.
  mutating func see(_ views: [SeenOpening], _ stage: DroneStage, now: Double) {
    guard guide.opening == nil, Self.phase(stage) == guide.phase else { return }
    guide.observeOpenings(views, now: now)
  }

  var door: (offer: DoorOffer, picture: CameraFrame)? {
    guide.opening.map {
      (DoorOffer(kind: $0.kind, text: $0.text, pictureMs: $0.pictureMs), $0.picture)
    }
  }

  mutating func answerDoor(
    _ answer: MissionAnswer, shown: AreaProposal, pictureMs: Int, now: Double
  ) -> Bool {
    guide.answerOpening(answer, shown: shown, pictureMs: pictureMs, now: now)
  }

  /// Whether the drone, with the air the guard keeps around it, could ever get in there.
  func fits(_ area: AreaProposal) -> Bool {
    guide.mission.canPropose(
      area, halfExtents: halfExtents, clearance: clearance, property: property)
  }

  mutating func install(_ id: String, _ confirmed: Mission, now: Double) -> Bool {
    guide.installOpening(id, confirmed: confirmed, now: now)
  }

  mutating func cannotFit(_ id: String) -> Bool { guide.cannotFit(id) }

  mutating func passed(_ pose: PoseEstimate, now: Double) { guide.checkEntry(pose, now: now) }

  /// Requests still waiting whose area the explorer has given up on.
  func refused(_ areas: Set<String>) -> [String] {
    guide.requests.filter { $0.state == .waiting && areas.contains($0.target.id) }
      .map(\.questionID)
  }

  func request(_ id: String) -> (kind: SeenOpening.Kind, area: AreaProposal)? {
    guide.requests.first { $0.questionID == id }.map { ($0.kind, $0.target.area) }
  }

  var waiting: Bool { guide.requests.contains { $0.state == .waiting } }

  /// How each yes ended so far, as the web hears it.
  func passages(leg: Int) -> [WebAnswer] {
    guide.requests.filter { $0.state != .waiting }.map {
      WebAnswer(
        leg: leg, questionId: $0.questionID, choice: .scan, shown: $0.target.area,
        pictureMs: $0.pictureMs, passage: $0.state.rawValue)
    }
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
    var opening: String?
    var pictureMs: Int?
  }
  var leg = 0
  var sequence = 0
  let scan, mayFly, avoid: [AreaProposal]
  let done: [String]
  let found: [AreaProposal]
  var question: Question?

  init(_ talk: FlightTalk, areas: [FoundArea], question: Question?) {
    let mission = talk.guide.mission
    // The guard has taken these back, whatever the mission it once confirmed still says.
    let closed = Set(talk.guide.requests.filter { $0.state == .cantFit }.map(\.target.id))
    scan = mission.scan.map(\.proposal).filter { !closed.contains($0.id) }
    mayFly = mission.mayFly.map(\.proposal).filter { !closed.contains($0.id) }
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
  /// Which picture was on the card. Only for doors.
  var pictureMs: Int?
  /// Later word on a yes: "entered" or "cantFit". Only ever sent.
  var passage: String?

  struct Board: Decodable { let answer: WebAnswer? }
}
