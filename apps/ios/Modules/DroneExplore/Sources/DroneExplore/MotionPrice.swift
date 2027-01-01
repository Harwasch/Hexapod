import DroneKit
import Foundation

/// A planning veto only. The live directional and measured-velocity
/// brakes are still proved separately for each command.
struct MotionPrice {
  var box: Point
  let stop: Double
  var margin: Point = .zero

  func permits(from p: Point, to q: Point, in map: Volume) -> Bool {
    let delta = q - p
    guard p.sane, q.sane, delta.length > 0.001, stop.isFinite, stop > 0,
      box.sane, box.min() > 0, box.max() < 10 else { return false }
    let stopped = q + delta * (stop / delta.length)
    return map.clear(p, q, box) && map.clear(q, p, box)
      && map.clear(q, stopped, box) && map.clear(stopped, q, box)
  }
}

/// Compare like with like. Use the last 64 distinct observations priced
/// at the SAME intended speed. Momentum is already in the price, so its
/// increase at launch must not be charged a second time as variability.
struct MotionSpread {
  static let speeds = [0.2, 0.1]
  private var history = [Double: [MotionPrice]]()
  private var latest = -Double.infinity

  mutating func observe(_ sweep: BrakeSweep, picture: Double) {
    guard picture.isFinite, picture > latest else { return }
    latest = picture
    for v in Self.speeds {
      let sample = sweep.motion(at: v)
      guard sample.box.sane, sample.stop.isFinite else { continue }
      if history[v]?.count == 64 { history[v]?.removeFirst() }
      history[v, default: []].append(sample)
    }
  }

  func price(_ sweep: BrakeSweep, speed: Double) -> MotionPrice {
    let live = sweep.motion(at: speed)
    guard let samples = history[speed], !samples.isEmpty else { return live }
    let index = samples.count - samples.count / 10 - 1
    let horizontal = samples.map { $0.box.x }.sorted()[index]
    let vertical = samples.map { $0.box.y }.sorted()[index]
    let stopping = samples.map(\.stop).sorted()[index]
    let dx = max(0, horizontal - live.box.x)
    let margin = Point(dx, max(0, vertical - live.box.y), dx)
    return MotionPrice(box: live.box + margin, stop: max(stopping, live.stop), margin: margin)
  }
}

/// Offline flight recorder. No decision consumes these events.
struct LegEvent: Encodable {
  let time: Double
  let event: String
  var position: Point?
  var target: Point?
  var speed: Double?
  var box: Point?
  var margin: Point?
  var stop: Double?
  var free: Double?
  var obstruction: Point?
  var state: String?

  #if os(Linux)
  static let enabled = ProcessInfo.processInfo.environment["DRONE_LEG_LOG"] == "1"
  #else
  static let enabled = false
  #endif

  func record() {
    #if os(Linux)
    guard Self.enabled, let data = try? JSONEncoder().encode(self) else { return }
    try? FileHandle.standardError.write(contentsOf: Data("leg ".utf8) + data + Data([10]))
    #endif
  }

  /// Identify a closed cell in the next swept slice. A geometric limit,
  /// hazard below or uncertain front may also veto the slice.
  static func probe(
    map: Volume, p: Point, direction: Point, now: Double, price: MotionPrice,
    available: Double, speed: Double
  ) {
    guard enabled else { return }
    var entry = LegEvent(
      time: now, event: "probe", position: p, target: p + direction, speed: speed,
      box: price.box, margin: price.margin, stop: price.stop, free: available)
    defer { entry.record() }
    if available >= 1.6 { return }
    let a = p + direction * available
    let b = a + direction * (Key.size / 2)
    let lo = Key(Point(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)) - price.box)
    let hi = Key(Point(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)) + price.box)
    for x in lo.x...hi.x {
      for z in lo.z...hi.z {
        for y in lo.y...hi.y {
          let k = Key(x, y, z)
          if !map.open(k, lifting: false) {
            entry.obstruction = k.centre
            entry.state = String(describing: map.state(k))
            return
          }
        }
      }
    }
  }
}
