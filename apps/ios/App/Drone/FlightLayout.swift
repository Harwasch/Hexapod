import DroneKit
import Foundation

/// The marker, edge handles and vertex shader use the same projection in points.
struct RoomViewpoint: Equatable {
  var size: CGSize
  var centre = World.zero
  var sampleScale: Double
  var yaw: Double
  var overhead: Bool
  var fraction: Double
  var eye: World? = nil
  var pitch: Double = 0.65
  var tilt: Double { overhead ? .pi / 2 : pitch }
  var anchor = PlanPoint(0.5, 0.5)
  var originY: Double { size.height * anchor.y }

  func project(_ p: World) -> CGPoint {
    let v = p - centre
    let x = v.x * cos(yaw) - v.z * sin(yaw)
    let z = v.z * cos(yaw) + v.x * sin(yaw)
    return CGPoint(
      x: size.width * anchor.x + x * sampleScale,
      y: originY + sampleScale * (z * sin(tilt) - v.y * cos(tilt)))
  }
}

/// The card and the view row share one slot above the flight controls.
enum FlightCard: CaseIterable {
  case none, offer, clear, notice, door, error, recovery, receipt
}

/// A loss event wins over a stale body in the same snapshot.
struct FlightPosition {
  let live: World?
  let lastSeen: World?
  let ahead: WayAhead?
  let lost: Bool
  var focus: World? { live ?? lastSeen }

  init(stage: DroneStage, point: World?, previous: World?, ahead: WayAhead?) {
    lost = stage.positionLost || (stage.needsStop && point == nil && previous != nil)
    live = lost ? nil : point
    lastSeen = lost ? previous : nil
    self.ahead = live == nil ? nil : ahead
  }
}

extension DroneStage {
  var positionLost: Bool { self == .lost || self == .reconnecting || self == .unresolved }
}

struct FlightLayout {
  let size: CGSize
  let stage: DroneStage
  let card: FlightCard
  let largeText: Bool
  var bottomInset: CGFloat = 0
  var compact: Bool { size.height < 730 }
  var lost: Bool { stage.positionLost }

  private var margin: CGFloat { compact ? 14 : 20 }
  private var width: CGFloat { size.width - 2 * margin }
  var stop: CGRect {
    let bottom = max(bottomInset, compact ? 18 : 38)
    return CGRect(x: margin, y: size.height - bottom - 64, width: width, height: 64)
  }
  var pause: CGRect {
    CGRect(x: margin, y: stop.minY - 26 - 52, width: (width - 10) * 0.45, height: 52)
  }
  var home: CGRect {
    CGRect(x: pause.maxX + 10, y: pause.minY, width: stop.maxX - pause.maxX - 10, height: 52)
  }
  var slot: CGRect {
    let height: CGFloat
    switch card {
    case .offer: height = compact ? (largeText ? 122 : 106) : (largeText ? 158 : 146)
    case .clear: height = compact ? 104 : 120
    case .none: height = compact ? 62 : 78
    default: height = 84
    }
    return CGRect(x: margin, y: pause.minY - 14 - height, width: width, height: height)
  }
  var answerHeight: CGFloat { largeText ? 50 : 46 }
  var answerWidth: CGFloat { (width - 2 * cardPadding - 16) * 0.28 }
  var cardPadding: CGFloat { compact ? 10 : 14 }
  var viewHeight: CGFloat { compact ? 44 : 50 }
  var viewWidth: CGFloat { (width - 16) * 0.31 }
  var cameraSize: CGSize { CGSize(width: width - 16 - 2 * viewWidth, height: slot.height) }

  /// Reserve headroom for the largest card even with nothing showing. Only the screen,
  /// measured position, view choice and fingers enter the projection.
  func viewpoint(
    following: Bool, point: World?, centre: World, width: Double, depth: Double,
    axis: Double, hand: World = World(0, 0, 1), fraction: Double = 1
  ) -> RoomViewpoint {
    let yaw = hand.x + 0.86 + axis
    let span = width * abs(cos(yaw - axis)) + depth * abs(sin(yaw - axis))
    let scale: Double = following ? Double(size.height) * 0.202 : (Double(size.width) - 20) / max(0.1, span)
    let anchor: Double = min(0.43, max(0.32, 0.60 - 142 / max(1, Double(size.height))))
    return RoomViewpoint(
      size: size, centre: following ? point ?? centre : centre, sampleScale: scale * hand.z,
      yaw: yaw, overhead: false, fraction: fraction, pitch: min(1.4, max(0.32, hand.y + 0.68)),
      anchor: PlanPoint(0.5, anchor))
  }

  struct Arrow {
    let point: CGPoint
    let radians: Double
  }

  /// A partially visible area needs no pointer, even if all its vertices are off screen.
  func arrow(to outline: [CGPoint]) -> Arrow? {
    let screen = CGRect(origin: .zero, size: size)
    let centre = CGPoint(x: screen.midX, y: screen.midY)
    guard outline.count >= 3, !encloses(centre, outline) else { return nil }
    var nearest = outline[0]
    var distance = CGFloat.infinity
    for i in outline.indices {
      let a = outline[i], b = outline[(i + 1) % outline.count]
      var first: CGFloat = 0, last: CGFloat = 1
      for (start, delta, limit) in [(a.x, b.x - a.x, size.width), (a.y, b.y - a.y, size.height)] {
        if delta == 0 {
          if start < 0 || start > limit { first = 2 }
        } else {
          let low = -start / delta, high = (limit - start) / delta
          first = max(first, min(low, high))
          last = min(last, max(low, high))
        }
      }
      if first <= last { return nil }
      let d = hypot(a.x - centre.x, a.y - centre.y)
      if d < distance { nearest = a; distance = d }
    }
    // Stop the pointer at the edge of the unobscured view, above the question.
    let top: CGFloat = compact ? 0 : 58
    let bounds = CGRect(x: 0, y: top, width: size.width, height: slot.minY - top)
      .insetBy(dx: 18, dy: 18)
    let dx = nearest.x - bounds.midX, dy = nearest.y - bounds.midY
    let t = min(bounds.width / (2 * abs(dx)), bounds.height / (2 * abs(dy)))
    return Arrow(
      point: CGPoint(x: bounds.midX + dx * t, y: bounds.midY + dy * t),
      radians: atan2(dy, dx))
  }
}

private func encloses(_ p: CGPoint, _ ring: [CGPoint]) -> Bool {
  var inside = false
  for i in ring.indices {
    let a = ring[i], b = ring[(i + 1) % ring.count]
    if (a.y > p.y) != (b.y > p.y),
      p.x < a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y)
    { inside.toggle() }
  }
  return inside
}

extension MissionDisplay {
  /// Only name an unambiguous scan area, never the offer or the next planned destination.
  var flightTitle: String {
    guard flow.stage == .explore, let p = body?.position, let scan = area?.draft.scan else {
      return title
    }
    return Self.areaName(at: p, in: scan) ?? title
  }

  static func areaName(at p: World, in scan: [Area]) -> String? {
    let matches = scan.filter { area in
      if let floor = area.floor, let ceiling = area.ceiling,
        p.y <= floor + area.error || p.y >= ceiling - area.error { return false }
      let point = PlanPoint(p.x, p.z)
      let ring = area.outline
      guard encloses(CGPoint(x: p.x, y: p.z), ring.map { CGPoint(x: $0.x, y: $0.y) })
      else { return false }
      for i in ring.indices {
        let delta = point - ring[i], edge = ring[(i + 1) % ring.count] - ring[i]
        let length2 = (edge * edge).sum()
        let t = length2 > 0 ? min(1, max(0, (delta * edge).sum() / length2)) : 0
        let d = delta - t * edge
        if (d * d).sum() <= area.error * area.error { return false }
      }
      return true
    }
    guard matches.count == 1, let name = matches.first?.name, !name.isEmpty else { return nil }
    return name
  }
}

func flightTime(_ seconds: Double?) -> String? {
  guard let seconds, seconds.isFinite, seconds >= 0, seconds < Double(Int.max) else { return nil }
  return seconds < 60 ? "\(Int(seconds)) sec left" : "\(Int(seconds / 60)) min left"
}
