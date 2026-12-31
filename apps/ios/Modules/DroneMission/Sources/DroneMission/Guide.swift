import DroneKit
import Foundation

/// Update on every safety transition, even if the network task hasn't returned.
/// The flight loop never awaits an answer. Use a fresh guide per battery.
public struct MissionGuide: Sendable {
  public enum Phase: String, Sendable, Codable { case takingOff, flying, landing, fault, landed }

  public struct Request: Sendable {
    public let id: UUID
    public let event: MissionEvent
    public let time: Double
    public let areas: [FoundArea]
    public let batteryPercent: Double
    fileprivate let pictureID: String?
  }

  public struct Plan: Sendable, Equatable {
    public let missing: [String]
    public let next: [String]
  }

  /// As the flight guard holds it. Only a mission the guard returned ever replaces this.
  public private(set) var mission: Mission
  /// Areas a person said yes to after landing. The next battery's guard asks about them again.
  public private(set) var added: [AreaProposal] = []
  public private(set) var phase: Phase = .takingOff
  public private(set) var question: MissionQuestion?
  public private(set) var pending: Request?
  public private(set) var muted = false
  public private(set) var skipped: Set<String> = []
  public private(set) var order: [String]
  private var current: [String: FoundArea] = [:]
  private var lastTime = -Double.infinity
  private var lastAsk = -Double.infinity
  private var offered: Set<String> = []
  private var unanswered: [MissionQuestion] = []
  private var finished: Set<String> = []
  private var battery = 0.0
  private var landingStarted = false
  private let halfExtents: SIMD3<Double>
  private let clearance: Double
  private let property: [AreaProposal]

  /// `property` holds the lines the phone knows of. No question ever reaches past them.
  public init(mission: Mission, halfExtents: SIMD3<Double>, clearance: Double = 0.2,
    property: [AreaProposal] = [])
  {
    self.clearance = clearance
    self.mission = mission
    self.property = property
    self.halfExtents = halfExtents
    let ids = mission.scan.map(\.id)
    var seen = Set<String>()
    order = (mission.order + ids).filter { ids.contains($0) && seen.insert($0).inserted }
  }

  /// Reconfigure an exploring flight only when this changes. Nil carries no
  /// instruction (including during landing). Keep the complete mission for resume.
  public var explorationMission: Mission? {
    guard phase == .flying, mission.isConfirmed else { return nil }
    let active = order.filter { !finished.contains($0) && !skipped.contains($0) }
    let targets = active.compactMap { id in mission.scan.first { $0.id == id } }
    guard !targets.isEmpty, targets.count == active.count else { return nil }
    return Mission(scan: targets, mayFly: mission.mayFly, avoid: mission.avoid,
      launches: mission.launches, detail: mission.detail, heightLimit: mission.heightLimit,
      order: active)
  }

  public var plan: Plan {
    let missing = order.filter { !finished.contains($0) }
    var planned: [FoundArea] = []
    let next = missing.filter { id in
      guard !skipped.contains(id) else { return false }
      guard let target = current[id] else { return true }
      guard (planned + [target]).flightPercent <= 100 else { return false }
      planned.append(target)
      return true
    }
    return Plan(missing: missing, next: next)
  }

  /// The caller supplies usable battery AFTER reserving the trip home.
  public mutating func update(phase newPhase: Phase, areas: [FoundArea], batteryPercent: Double,
    now: Double)
  {
    // A stale landing signal may close questioning, but never establish touchdown.
    if phase == .landed && newPhase != .landed { return }
    if newPhase == .landing || newPhase == .landed {
      landingStarted = true
      if phase != .landed {
        dismiss()
        pending = nil
        phase = .landing
      }
    }
    guard advance(now), (0...100).contains(batteryPercent),
      !landingStarted || newPhase == .landing || newPhase == .landed || newPhase == .fault
    else { suspend(); return }
    if phase != newPhase { dismiss(); pending = nil }
    phase = newPhase
    battery = batteryPercent
    current.removeAll(keepingCapacity: true)
    for area in areas {
      guard area.area.isValid, (0...1).contains(area.coverage),
        (0...100).contains(area.batteryPercent), current[area.id] == nil
      else { suspend(); current.removeAll(); return }
      current[area.id] = area
    }
    if let q = question, !eligible(q.target) { dismiss() }
    tick(now: now)
  }

  /// Pass nil for pictureID if an image isn't suitable for display. No model-provided
  /// caption, label or free-form question ever goes to speech or the card.
  @discardableResult
  public mutating func observe(_ event: MissionEvent, now: Double, online: Bool,
    pictureID: String? = nil) -> Request?
  {
    guard advance(now), phase == .flying, mission.isConfirmed else { return nil }
    tick(now: now)
    switch event {
    case .finished(let id):
      guard order.contains(id) else { return nil }
      finished.insert(id)
    case .blocked(let id, _), .stalled(let id):
      guard order.contains(id) else { return nil }
    case .adjacent(let id):
      guard let area = current[id], canAsk(area, now) else { return nil }
    case .batteryShort, .spoken: break
    }
    guard pending == nil, question == nil else { return nil }
    let request = Request(id: UUID(), event: event, time: now,
      areas: current.values.sorted { $0.id < $1.id }, batteryPercent: battery, pictureID: pictureID)
    if online { pending = request; return request }
    fallback(request, now)
    return nil
  }

  /// Call from the phone's monotonic clock. A stalled or uncancellable transport
  /// cannot extend the deadline, and a late reply can't win against the local rule.
  public mutating func tick(now: Double) {
    guard advance(now) else { return }
    if let q = question, now - q.askedAt >= 30 { dismiss() }
    if let r = pending, now - r.time >= 8 {
      pending = nil
      fallback(r, now)
    }
    if phase == .landed, question == nil, !muted, now - lastAsk >= 60 {
      while !unanswered.isEmpty {
        let missed = unanswered.removeFirst()
        // A new question can quote a fresh cost for the same frozen outline.
        if let latest = current[missed.target.id], latest.area == missed.target.area, eligible(latest) {
          present(latest, now, missed.pictureID)
          break
        }
      }
    }
  }

  /// HTTP error, decoding error or unavailable guide: pass nil.
  public mutating func receive(_ data: Data?, for id: UUID, now: Double) {
    guard let r = pending, r.id == id, advance(now), phase == .flying else { return }
    pending = nil
    guard now - r.time < 8, let data, data.count <= 8192,
      let reply = try? JSONDecoder().decode(Advice.self, from: data)
    else { fallback(r, now); return }
    let known = Set(r.areas.filter { current[$0.id]?.area == $0.area }.map(\.id))
    let ids = reply.ids.filter { known.contains($0) && order.contains($0) && !finished.contains($0) }
    switch reply.action {
    case .nothing: break
    case .skip: skipped.formUnion(ids)
    case .reorder:
      order = ids + order.filter { !ids.contains($0) }
    case .ask:
      if case .adjacent(let target) = r.event, reply.ids == [target] { fallback(r, now) }
    }
  }

  public mutating func dontAsk() {
    muted = true
    question = nil
    pending = nil
    unanswered.removeAll()
  }

  /// Invoke only from the local controls or the authenticated winning answer.
  /// In flight a yes counts only with `confirmed`, the mission the flight guard returned for it: what
  /// is held here plus exactly the area shown. On the ground it only sets up the next battery.
  @discardableResult
  public mutating func personPressed(_ answer: MissionAnswer, confirmed: Mission? = nil,
    now: Double) -> Bool
  {
    guard advance(now), let q = question, q.id == answer.questionID,
      now - q.askedAt < 30, eligible(q.target)
    else { return false }
    switch answer.choice {
    case .dontAsk: dontAsk()
    case .notNow: question = nil
    case .scan:
      if phase == .landed {
        added.append(q.target.area)
      } else {
        guard let confirmed, adds(q.target.area, confirmed) else { return false }
        mission = confirmed
      }
      question = nil
      order.append(q.target.id)
    }
    return true
  }

  private func adds(_ area: AreaProposal, _ next: Mission) -> Bool {
    let draft = mission.proposingAddition(area)
    return next.isConfirmed && next.scan.dropLast() == mission.scan[...]
      && next.mayFly.dropLast() == mission.mayFly[...] && next.scan.last?.proposal == area
      && next.mayFly.last?.proposal == area && next.avoid == draft.avoid
      && next.launches == draft.launches && next.detail == draft.detail
      && next.heightLimit == draft.heightLimit && next.order == draft.order
  }

  private mutating func advance(_ now: Double) -> Bool {
    guard now.isFinite, now >= 0, now >= lastTime else { return false }
    lastTime = now
    return true
  }

  private mutating func suspend() {
    dismiss()
    pending = nil
    if !landingStarted || phase == .landed { phase = .fault }
  }

  private mutating func dismiss() {
    if let q = question, phase == .flying { unanswered.append(q) }
    question = nil
  }

  private func eligible(_ target: FoundArea) -> Bool {
    guard !muted, phase == .flying || phase == .landed, !order.contains(target.id),
      let latest = current[target.id], latest.area == target.area, latest.coverage < 1,
      latest.batteryPercent == target.batteryPercent,
      latest.batteryPercent <= (phase == .landed ? 100 : battery)
    else { return false }
    return mission.containsTarget(target.area, halfExtents: halfExtents)
      || mission.canPropose(target.area, halfExtents: halfExtents, clearance: clearance,
        property: property)
  }

  private func canAsk(_ area: FoundArea, _ now: Double) -> Bool {
    question == nil && !offered.contains(area.id) && now - lastAsk >= 60 && eligible(area)
  }

  private mutating func fallback(_ request: Request, _ now: Double) {
    guard case .adjacent(let id) = request.event,
      let area = request.areas.first(where: { $0.id == id }), canAsk(area, now) else { return }
    present(area, now, request.pictureID)
  }

  private mutating func present(_ area: FoundArea, _ now: Double, _ pictureID: String?) {
    offered.insert(area.id)
    lastAsk = now
    question = MissionQuestion(id: UUID().uuidString, target: area, askedAt: now, pictureID: pictureID)
  }
}

private struct Advice: Decodable {
  enum Action: String, Decodable { case nothing, ask, reorder, skip }
  let action: Action
  let ids: [String]

  init(from decoder: Decoder) throws {
    let values = try decoder.container(keyedBy: Field.self)
    guard Set(values.allKeys.map(\.stringValue)) == ["action", "ids"] else { throw Invalid() }
    action = try values.decode(Action.self, forKey: Field(stringValue: "action"))
    ids = try values.decode([String].self, forKey: Field(stringValue: "ids"))
    guard ids.count <= 64, Set(ids).count == ids.count,
      (action == .nothing) == ids.isEmpty, action != .ask || ids.count == 1
    else { throw Invalid() }
  }

  struct Invalid: Error {}
  struct Field: CodingKey {
    let stringValue: String
    var intValue: Int? { nil }
    init(stringValue: String) { self.stringValue = stringValue }
    init?(intValue: Int) { return nil }
  }
}

extension Mission {
  /// Check every edge in one permission and reject any exclusion enclosed by the target.
  /// Found volumes describe the desired positions of the camera centre.
  public func containsTarget(_ target: AreaProposal, halfExtents h: SIMD3<Double>) -> Bool {
    guard target.isValid, let lo = target.floor, let hi = target.ceiling,
      h.x >= 0, h.y >= 0, h.z >= 0, isConfirmed else { return false }
    let y = (lo + hi) / 2
    let box = h + SIMD3(target.error, (hi - lo) / 2 + target.error, target.error)
    let points = target.outline.map { SIMD3($0.x, y, $0.y) }
    for hole in avoid {
      let p = hole.outline[0]
      var inside = false
      for i in points.indices {
        let a = points[i], b = points[(i + 1) % points.count]
        guard (a.z > p.y) != (b.z > p.y) else { continue }
        if p.x < (b.x - a.x) * (p.y - a.z) / (b.z - a.z) + a.x { inside.toggle() }
      }
      if inside { return false }
    }
    func fits(_ permission: Area) -> Bool {
      let region = Mission(scan: scan, mayFly: [permission], avoid: avoid, heightLimit: heightLimit)
      return points.indices.allSatisfy { i in
        region.allows(from: points[i], to: points[(i + 1) % points.count], halfExtents: box)
      }
    }
    // FlightGuard independently fences against the original parcel, even
    // when that parcel was supplied as a scan target only.
    let parcels = (mayFly + scan).filter { $0.source == .parcel }
    return mayFly.contains(where: fits) && (parcels.isEmpty || parcels.contains(where: fits))
  }
}
