import DroneKit
import DroneMission
import Foundation
import Synchronization

/// The exact outline a guard put up for a person's yes. Named apart from the screens' own preview.
typealias ShownMission = DroneKit.MissionPreview

/// What this phone holds about the place. Only `mayFly` can become a permission to fly.
struct FlightSite: Sendable, Equatable {
  var held, mayFly: [AreaProposal]
  var avoid = [AreaProposal]()
  var ceiling: Double
  var planNorth, phoneNorth: SIMD2<Double>?

  /// One room, inside the walls the person saw and moved. Its outline is read in 5 cm steps.
  static func room(_ room: SpinRoom) -> Self {
    let area = AreaProposal(
      id: "room", name: "Room", source: .spin, outline: room.space.outline, error: 0.05)
    return Self(held: [area], mayFly: [area], ceiling: room.flightCeiling)
  }
}

extension AreaProposal {
  func with(id: String? = nil, outline: [PlanPoint]? = nil) -> Self {
    Self(
      id: id ?? self.id, name: name, source: source, outline: outline ?? self.outline,
      error: error, floor: floor, ceiling: ceiling)
  }

  private var corners: [PlanPoint] {
    Array(outline.dropLast(outline.count > 1 && outline.first == outline.last ? 1 : 0))
  }

  private func turn(_ a: PlanPoint, _ b: PlanPoint, _ p: PlanPoint) -> Double {
    (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
  }

  /// Metres to the outline, positive inside.
  func depth(of p: PlanPoint) -> Double {
    let ring = corners
    var inside = false
    var nearest = Double.infinity
    for i in ring.indices {
      let a = ring[i]
      let b = ring[(i + 1) % ring.count]
      if (a.y > p.y) != (b.y > p.y), (turn(a, b, p) > 0) == (b.y > a.y) { inside.toggle() }
      let v = b - a
      let n = (v * v).sum()
      let d = p - a - v * (n > 0 ? min(1, max(0, ((p - a) * v).sum() / n)) : 0)
      nearest = min(nearest, (d * d).sum().squareRoot())
    }
    return inside ? nearest : -nearest
  }

  /// All of `other` lies in here, to a hundredth of a millimetre, in height too.
  func covers(_ other: AreaProposal) -> Bool {
    let slack = 1e-5
    if let floor, let ceiling {
      guard let low = other.floor, let high = other.ceiling, low >= floor - slack,
        high <= ceiling + slack
      else { return false }
    }
    let ring = corners
    let inner = other.corners
    guard ring.count >= 3, inner.count >= 3, inner.allSatisfy({ depth(of: $0) >= -slack }),
      ring.allSatisfy({ other.depth(of: $0) <= slack })
    else { return false }
    for i in ring.indices {
      let a = ring[i]
      let b = ring[(i + 1) % ring.count]
      for j in inner.indices {
        let c = inner[j]
        let d = inner[(j + 1) % inner.count]
        let s = (turn(a, b, c), turn(a, b, d), turn(c, d, a), turn(c, d, b))
        if min(abs(s.0), abs(s.1), abs(s.2), abs(s.3)) > slack, (s.0 > 0) != (s.1 > 0),
          (s.2 > 0) != (s.3 > 0)
        {
          return false
        }
      }
    }
    return true
  }

  /// The outline with one side pushed out by some metres.
  func moved(edge i: Int, outward: Double) -> Self? {
    var ring = corners
    guard ring.indices.contains(i), outward.isFinite else { return nil }
    let j = (i + 1) % ring.count
    let v = ring[j] - ring[i]
    let length = (v * v).sum().squareRoot()
    guard length > 0 else { return nil }
    var area = 0.0
    for k in ring.indices { area += turn(ring[0], ring[k], ring[(k + 1) % ring.count]) }
    let out = PlanPoint(v.y, -v.x) * ((area > 0 ? outward : -outward) / length)
    ring[i] += out
    ring[j] += out
    let next = with(outline: ring)
    return next.isValid ? next : nil
  }
}

/// What the person reviews before a flight. Nothing in here is a permission: only the guard's own
/// preview, pressed by the person, is.
struct FlightPlan: Sendable, Equatable {
  let site: FlightSite
  private(set) var scan, avoid: [AreaProposal]
  private(set) var detail = Mission.Detail.standard
  private(set) var height: Double
  /// Where earlier batteries of this scan took off.
  var launches = [World]()
  /// Doors a person was already asked about in this room, whatever they said.
  var asked = [World]()
  /// The outline of every question so far, doors and plain ground alike.
  var offered = [AreaProposal]()

  /// Everywhere the drone may fly.
  init(_ site: FlightSite) {
    self.site = site
    (scan, avoid, height) = (site.mayFly, site.avoid, site.ceiling)
  }

  /// The guide may pick and trim outlines this phone holds. It can't add, move or grow one, drop an
  /// exclusion or raise the ceiling.
  init?(_ proposal: MissionProposal, site: FlightSite) {
    guard
      proposal.draft(
        held: site.held, mayFly: site.mayFly, avoid: site.avoid, launches: [],
        maximumY: site.ceiling) != nil,
      proposal.scan.allSatisfy({ item in
        site.held.contains { $0.id == item.id && $0.covers(item) }
          && site.mayFly.contains { $0.covers(item) }
      })
    else { return nil }
    self.init(site)
    scan = proposal.scan
    avoid += proposal.avoid.filter { !site.avoid.contains($0) }
    detail = proposal.detail
    height = proposal.heightLimit
  }

  /// What is left after a flight, for the next battery. Every outline needs a new yes.
  init(
    after flown: Mission, next: [String], added: [AreaProposal], site: FlightSite, leg: Int,
    launch: World?, without leftOver: Set<String> = []
  ) {
    // The next battery numbers what it finds from one again.
    func kept(_ area: AreaProposal) -> AreaProposal {
      area.source == .found && !area.id.hasPrefix("leg")
        ? area.with(id: "leg\(leg):\(area.id)") : area
    }
    // Ground a person added beyond the first outline is shown, and asked for, again.
    var site = site
    for area in flown.mayFly.map(\.proposal) + added
    // A room it never got into is a new start from there, not ground for the next battery.
    where !leftOver.contains(area.id)
      && !site.mayFly.contains(where: { $0.id == kept(area).id || $0.covers(area) }) {
      site.mayFly.append(kept(area))
    }
    self.init(site)
    let targets = flown.scan.map(\.proposal) + added
    let left = next.compactMap { id in targets.first { $0.id == id } }
    if !left.isEmpty { scan = left.map(kept) }
    avoid = flown.avoid.map(\.proposal)
    detail = flown.detail
    height = flown.heightLimit
    launches = flown.launches + (launch.map { [$0] } ?? [])
  }

  var draft: Mission {
    // An edited target and the permission around it can't share a name in the guard.
    let targets = scan.map { item in
      site.mayFly.contains { $0.id == item.id && $0 != item }
        ? item.with(id: "scan:" + item.id) : item
    }
    return Mission(
      scan: targets.map(Area.init), mayFly: site.mayFly.map(Area.init),
      avoid: avoid.map(Area.init), launches: launches, detail: detail, heightLimit: height,
      order: targets.map(\.id))
  }

  /// A target stays inside the permission. An exclusion can only grow.
  @discardableResult mutating func move(_ index: Int, edge: Int, outward: Double) -> Bool {
    if scan.indices.contains(index) {
      guard let next = scan[index].moved(edge: edge, outward: outward),
        site.mayFly.contains(where: { $0.covers(next) })
      else { return false }
      scan[index] = next
      return true
    }
    let i = index - scan.count
    guard avoid.indices.contains(i), outward >= 0,
      let next = avoid[i].moved(edge: edge, outward: outward), next.covers(avoid[i])
    else { return false }
    avoid[i] = next
    return true
  }

  mutating func raise(_ metres: Double) {
    if metres.isFinite { height = min(site.ceiling, height + metres) }
  }

  /// The person drew or walked an edge instead of naming an area.
  mutating func outline(_ ring: [PlanPoint], source: AreaProposal.Source) -> Bool {
    let area = AreaProposal(
      id: "mine", name: "My area", source: source, outline: ring,
      error: source == .walked ? 0.3 : 0.05)
    guard area.isValid, site.mayFly.contains(where: { $0.covers(area) }) else { return false }
    scan = [area]
    return true
  }
}

/// The phone's own path while the person walks around an area.
struct WalkedEdge: Sendable, Equatable {
  private(set) var points = [PlanPoint]()
  mutating func add(_ p: PlanPoint) {
    guard p.x.isFinite, p.y.isFinite, points.count < 512 else { return }
    if let last = points.last {
      let v = p - last
      guard (v * v).sum() >= 0.09 else { return }
    }
    points.append(p)
  }
}

/// Words that answer the question by themselves. Anything longer is not an answer.
func spokenChoice(_ words: String) -> MissionAnswer.Choice? {
  let text = words.lowercased().replacingOccurrences(of: "’", with: "'")
    .trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
  switch text {
  case "yes", "yes please", "scan it too": return .scan
  case "no", "no thanks", "not now": return .notNow
  case "don't ask": return .dontAsk
  default: return nil
  }
}

/// Nil when the work fails or time is up, whichever comes first, even if the work can't be cancelled.
func within<T: Sendable>(
  _ seconds: Double, _ work: @escaping @Sendable () async throws -> T
) async -> T? {
  await withCheckedContinuation { (waiter: CheckedContinuation<T?, Never>) in
    let gate = Once(waiter)
    let task = Task { gate.finish(try? await work()) }
    Task {
      try? await Task.sleep(for: .seconds(seconds))
      gate.finish(nil)
      task.cancel()
    }
  }
}

private final class Once<T: Sendable>: Sendable {
  private let waiter: Mutex<CheckedContinuation<T?, Never>?>
  init(_ waiter: CheckedContinuation<T?, Never>) { self.waiter = Mutex(waiter) }
  func finish(_ value: T?) {
    let open = waiter.withLock { slot in
      defer { slot = nil }
      return slot
    }
    open?.resume(returning: value)
  }
}
