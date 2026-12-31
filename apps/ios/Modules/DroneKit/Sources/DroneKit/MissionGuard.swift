import Foundation

/// Keep this capability with the local human input handler. Neither the guide nor the
/// explorer needs a reference. Limits are absolute spin Y and cannot be raised by a draft.
public final class MissionControls: Sendable {
  let ceiling: Double
  let tieError: Double
  public init(aircraftCeiling: Double, legalCeiling: Double, tieError: Double) {
    ceiling = aircraftCeiling.isFinite && legalCeiling.isFinite
      ? min(aircraftCeiling, legalCeiling) : -.infinity
    self.tieError = tieError.isFinite && tieError >= 0 ? tieError : .infinity
  }
}

/// A single presentation on a single guard. The exact value to draw is immutable.
/// This object cannot be decoded from guide output or a saved mission.
public final class MissionPreview: Sendable {
  public let draft: Mission
  fileprivate let time: Double
  fileprivate init(_ draft: Mission, at time: Double) {
    self.draft = draft
    self.time = time
  }
}

public extension Mission {
  /// The only permitted in-flight edit. The new area still needs a press on this preview.
  func proposingAddition(_ proposal: AreaProposal) -> Mission {
    let area = Area(proposal)
    return Mission(scan: scan + [area], mayFly: mayFly + [area], avoid: avoid,
      launches: launches, detail: detail, heightLimit: heightLimit, order: order)
  }
}

struct MissionGuard: Sendable {
  private let controls: MissionControls?
  private var pending: MissionPreview?
  private var launchDraft: Mission?
  private var acceptedAt = -Double.infinity
  private var lastEvent = -Double.infinity
  private var withdrawn = Set<String>()
  private(set) var mission: Mission?
  private var active: Mission?
  private var parcel: Mission?
  private(set) var tieError: Double

  init(_ controls: MissionControls?) {
    self.controls = controls
    tieError = controls?.tieError ?? .infinity
  }

  var ceiling: Double { min(controls?.ceiling ?? -.infinity, mission?.heightLimit ?? -.infinity) }

  mutating func preview(_ draft: Mission, at now: Double, flying: Bool) -> MissionPreview? {
    pending = nil
    guard controls != nil, now.isFinite, now >= 0, now >= lastEvent, now > acceptedAt,
      tieError.isFinite, tieError >= 0, controls?.ceiling.isFinite == true,
      abs(draft.heightLimit) <= 1e6, !draft.scan.isEmpty, !draft.mayFly.isEmpty,
      draft.scan.count <= 256, draft.mayFly.count <= 256, draft.avoid.count <= 256,
      draft.launches.count <= 256, draft.order.count <= 256,
      draft.launches.allSatisfy({ abs($0.x) <= 1e6 && abs($0.y) <= 1e6 && abs($0.z) <= 1e6 })
    else { return nil }
    if mission != nil && !flying {
      // Never turn a stored confirmation into a new ticket. The same original,
      // unconfirmed outline must be displayed and signed again.
      guard now - acceptedAt > 60, draft == launchDraft else { return nil }
    } else if let mission {
      guard let added = draft.mayFly.last, added.confirmedAt == nil,
        added.source != .parcel, draft == mission.proposingAddition(added.proposal)
      else { return nil }
    } else {
      guard !flying else { return nil }
    }
    // Bound hostile polygon work before checking simplicity. A shared scan/flight ID
    // must describe exactly the same geometry in both lists.
    var ids: [String: AreaProposal] = [:]
    var vertices = 0
    for list in [draft.scan, draft.mayFly, draft.avoid] {
      var local = Set<String>()
      for area in list {
        vertices += area.outline.count
        guard vertices <= 8192, local.insert(area.id).inserted,
          area.id.utf8.count <= 256, area.name.utf8.count <= 1024,
          ids[area.id] == nil || ids[area.id] == area.proposal,
          mission != nil || area.confirmedAt == nil, area.confirmedAt != nil || area.proposal.isValid
        else { return nil }
        ids[area.id] = area.proposal
      }
    }
    let preview = MissionPreview(draft, at: now)
    lastEvent = now
    pending = preview
    return preview
  }

  mutating func confirm(_ shown: MissionPreview, current: Mission, using key: MissionControls,
    at now: Double) -> Mission?
  {
    guard key === controls, pending === shown else { return nil }
    pending = nil
    guard current == shown.draft, (0...60).contains(now - shown.time), now > acceptedAt
    else { return nil }
    func press(_ areas: [Area]) -> [Area] {
      areas.compactMap { area in
        if area.confirmedAt != nil { return area } // Exact immutable prefix, checked in preview.
        return area.proposal.confirmedByPersonPress(shown: area.proposal, at: now)
      }
    }
    let result = Mission(scan: press(current.scan), mayFly: press(current.mayFly),
      avoid: press(current.avoid), launches: current.launches, detail: current.detail,
      heightLimit: current.heightLimit, order: current.order)
    guard result.isConfirmed, result.scan.count == current.scan.count,
      result.mayFly.count == current.mayFly.count, result.avoid.count == current.avoid.count
    else { return nil }
    if mission == nil {
      launchDraft = current
      let parcels = (result.mayFly + result.scan).filter { $0.source == .parcel }
      if !parcels.isEmpty {
        parcel = Mission(scan: parcels, mayFly: parcels, heightLimit: result.heightLimit)
      }
    }
    mission = result
    acceptedAt = now
    lastEvent = now
    refresh()
    return result
  }

  func ready(at now: Double) -> Bool {
    active?.isConfirmed == true && (0...60).contains(now - acceptedAt)
  }

  private mutating func refresh() {
    guard let mission else { return }
    active = Mission(scan: mission.scan, mayFly: mission.mayFly.filter { !withdrawn.contains($0.id) },
      avoid: mission.avoid, heightLimit: mission.heightLimit)
  }

  /// Withdrawals are irreversible vetoes for this sortie. They never edit a confirmed outline.
  mutating func withdraw(_ id: String) {
    guard mission?.mayFly.contains(where: { $0.id == id }) == true else { return }
    pending = nil
    withdrawn.insert(id)
    refresh()
  }

  /// Keep every outline in its original spin frame. The bound includes displacement from
  /// the original tie across the entire site. An unknown bound closes the site.
  mutating func tighten(error: Double, displacement: Double) {
    pending = nil
    guard error.isFinite, error >= 0, displacement.isFinite, displacement >= 0 else {
      tieError = .infinity
      return
    }
    tieError = max(tieError, error + displacement)
  }

  func allows(_ start: SIMD3<Double>, _ end: SIMD3<Double>, box: SIMD3<Double>) -> Bool {
    guard let active, tieError.isFinite, tieError >= 0 else { return false }
    let h = box + SIMD3(repeating: tieError)
    return max(start.y, end.y) + h.y < ceiling
      && active.allows(from: start, to: end, halfExtents: h)
      && (parcel?.allows(from: start, to: end, halfExtents: h) ?? true)
  }
}

extension MissionGuard {
  /// Outside the fence only the guard may choose a direction. Enumerate direct entries
  /// perpendicular to permission edges, inset corners and the last known interior point.
  /// Each candidate still needs an independent continuous free-space and exclusion check.
  func entry(from p: SIMD3<Double>, box: SIMD3<Double>, previous: SIMD3<Double>?,
    space: any FreeSpace) -> SIMD3<Double>?
  {
    guard let active, active.isConfirmed, tieError.isFinite, tieError >= 0,
      p.y + box.y + tieError < ceiling else { return nil }
    typealias Point = SIMD2<Double>
    let origin = Point(p.x, p.z)
    let radius = hypot(box.x + tieError, box.z + tieError)
    var candidates: [(Double, SIMD3<Double>)] = []
    func include(_ point: Point) {
      let distance = hypot(point.x - p.x, point.y - p.z)
      if distance > 0 && distance <= 100 {
        candidates.append((distance, SIMD3(point.x, p.y, point.y)))
      }
    }
    if let previous { include(Point(previous.x, previous.z)) }
    for area in active.mayFly {
      let ring = area.outline.dropLast(area.outline.first == area.outline.last ? 1 : 0)
      let inset = radius + area.error + 0.05
      let sign = ring.indices.reduce(0.0) { sum, i in
        let a = ring[i] - ring[0], b = ring[(i + 1) % ring.count] - ring[0]
        return sum + a.x * b.y - b.x * a.y
      } > 0 ? 1.0 : -1.0
      func normal(_ v: Point) -> Point {
        Point(-v.y, v.x) * (sign / hypot(v.x, v.y))
      }
      for i in ring.indices {
        let a = ring[i], edge = ring[(i + 1) % ring.count] - a
        let n = normal(edge)
        let t = ((origin - a) * edge).sum() / (edge * edge).sum()
        include(a + edge * min(1, max(0, t)) + n * inset)
        let prior = normal(a - ring[(i + ring.count - 1) % ring.count])
        let scale = 1 + (prior * n).sum()
        if scale > 0 { include(a + (prior + n) * (inset / scale)) }
      }
    }

    // A separating plane proves the entire capsule misses the exclusion. Reject ambiguous
    // corridors (including a start inside an exclusion) and prefer landing in place.
    func separated(_ area: Area, _ end: SIMD3<Double>, _ swept: SIMD3<Double>) -> Bool {
      let vertical = swept.y + tieError + area.error
      if let floor = area.floor, let top = area.ceiling,
        p.y + vertical < floor || p.y - vertical > top { return true }
      let pad = hypot(swept.x + tieError, swept.z + tieError) + area.error
      let delta = Point(end.x, end.z) - origin
      let along = delta / hypot(delta.x, delta.y)
      for axis: Point in [[1, 0], [0, 1], along, [-along.y, along.x]] {
        let limit = (delta * axis).sum()
        if area.outline.allSatisfy({ (($0 - origin) * axis).sum() < min(0, limit) - pad })
          || area.outline.allSatisfy({ (($0 - origin) * axis).sum() > max(0, limit) + pad }) {
          return true
        }
      }
      return false
    }
    // Bound fallback work on hostile outlines. Unverified routes are never attempted.
    for (distance, end) in candidates.sorted(by: { $0.0 < $1.0 }).prefix(32) {
      guard allows(end, end, box: box) else { continue }
      let swept = box + SIMD3(distance * sin(0.15), 0, distance * sin(0.15))
      let unit = (end - p) / distance
      guard active.avoid.allSatisfy({ separated($0, end, swept) }),
        space.freeTravel(from: p, along: unit, halfExtents: swept, limit: distance) == distance
      else { continue }
      return end
    }
    return nil
  }
}
