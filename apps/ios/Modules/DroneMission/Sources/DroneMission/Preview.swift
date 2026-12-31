import Foundation
import DroneKit

/// Decode the planning response, never a Mission. Freeze the whole preview for
/// display. Keep flight permissions and any existing exclusions local.
public struct MissionProposal: Decodable, Equatable, Sendable {
  public let scan, avoid: [AreaProposal]
  public let order: [String]
  public let heightLimit: Double
  public let detail: Mission.Detail
  public let question: String?

  /// No free text supplied by the model is displayed.
  public var prompt: String? {
    guard let question else { return nil }
    return question == "Draw or walk the edge?" ? question : "Which area?"
  }

  /// For planning only, before arming. The guide cannot grant permission, replace
  /// a mandatory exclusion or raise the locally selected ceiling.
  public func draft(held: [AreaProposal], mayFly: [AreaProposal], avoid required: [AreaProposal],
    launches: [SIMD3<Double>], maximumY: Double) -> Mission?
  {
    guard question == nil, !scan.isEmpty, !mayFly.isEmpty, heightLimit <= maximumY,
      heightLimit.isFinite, maximumY.isFinite, order == scan.map(\.id),
      Set(held.map(\.id)).count == held.count,
      Set((scan + avoid).map(\.id)).count == scan.count + avoid.count else { return nil }
    for item in scan + avoid {
      guard item.isValid, let source = held.first(where: { $0.id == item.id }), source.isValid,
        source.source == item.source, source.error == item.error, source.name == item.name,
        source.floor == item.floor, source.ceiling == item.ceiling else { return nil }
      if avoid.contains(item), item != source { return nil }
    }
    // An edited scan target and its parent permission cannot share a guard ID.
    let targets = scan.map { item -> Area in
      guard mayFly.contains(where: { $0.id == item.id && item != $0 }) else { return Area(item) }
      return Area(AreaProposal(id: "scan:" + item.id, name: item.name, source: item.source,
        outline: item.outline, error: item.error, floor: item.floor, ceiling: item.ceiling))
    }
    let excluded = required + avoid.filter { !required.contains($0) }
    return Mission(scan: targets, mayFly: mayFly.map(Area.init), avoid: excluded.map(Area.init),
      launches: launches, detail: detail, heightLimit: heightLimit, order: targets.map(\.id))
  }
}

/// POST the encoded body to /api/v1/scenes/{scene_id}/mission using the owner's
/// existing transport. Keep the request ID on the phone for receive(_:for:now:).
public struct MissionBody: Encodable, Sendable {
  public struct Candidate: Encodable, Sendable {
    public let area: AreaProposal
    public let planNorth: SIMD2<Double>?
    public let selected: Bool
    public let coverage, batteryPercent: Double
    public init(area: AreaProposal, planNorth: SIMD2<Double>? = nil, selected: Bool = false,
      coverage: Double = 0, batteryPercent: Double = 0)
    {
      self.area = area
      self.planNorth = planNorth
      self.selected = selected
      self.coverage = coverage
      self.batteryPercent = batteryPercent
    }
    private enum Key: CodingKey { case planNorth, selected, coverage, batteryPercent }
    public func encode(to encoder: Encoder) throws {
      try area.encode(to: encoder)
      var c = encoder.container(keyedBy: Key.self)
      try c.encodeIfPresent(planNorth, forKey: .planNorth)
      try c.encode(selected, forKey: .selected)
      try c.encode(coverage, forKey: .coverage)
      try c.encode(batteryPercent, forKey: .batteryPercent)
    }
  }

  private struct Moment: Encodable {
    let event: String
    let target: String?
    let obstacle: MissionEvent.Obstacle?
    let phase = "flying"
    let batteryPercent: Double
    let canAsk: Bool
  }

  private let scanId: UUID
  private let instruction: String
  private let candidates: [Candidate]
  private let phoneNorth: SIMD2<Double>?
  private let heightLimit: Double
  private let pictures: [Data]
  private let moment: Moment?

  public init(scanID: UUID, instruction: String, candidates: [Candidate],
    phoneNorth: SIMD2<Double>?, heightLimit: Double)
  {
    self.scanId = scanID
    self.instruction = instruction
    self.candidates = candidates
    self.phoneNorth = phoneNorth
    self.heightLimit = heightLimit
    pictures = []
    moment = nil
  }

  public init(scanID: UUID, request: MissionGuide.Request, mission: Mission, pictures: [Data] = []) {
    scanId = scanID
    phoneNorth = nil
    heightLimit = mission.heightLimit
    self.pictures = Array(pictures.lazy.filter { $0.count <= 135_000 }.prefix(4))
    let selected = Set(mission.scan.map(\.id))
    candidates = request.areas.map {
      Candidate(area: $0.area, selected: selected.contains($0.id), coverage: $0.coverage,
        batteryPercent: $0.batteryPercent)
    }
    var target: String?, obstacle: MissionEvent.Obstacle?, message: String?
    let event: String
    switch request.event {
    case .adjacent(let id): event = "adjacent"; target = id
    case .finished(let id): event = "finished"; target = id
    case .stalled(let id): event = "stalled"; target = id
    case .blocked(let id, let reason): event = "blocked"; target = id; obstacle = reason
    case .batteryShort: event = "batteryShort"
    case .spoken(let words): event = "spoken"; message = words
    }
    instruction = message ?? ""
    moment = Moment(event: event, target: target, obstacle: obstacle,
      batteryPercent: request.batteryPercent, canAsk: event == "adjacent")
  }
}
