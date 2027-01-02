import DroneKit
import Foundation

/// A finite camera baseline. A target is never a motion permission.
/// Both tips and the live position must independently prove the way home.
struct RoomBaseline {
  let origin, tip: Point
  let key: Key
  let began, speed: Double
  private(set) var reversing = false
  let cause: RoomInterruptions.Cause
  var landmark: Point?
  var measured = false

  /// A range on this landmark is an observation objective only. It
  /// cannot mark a cell free, confirm a fix or certify a return route.
  static func range(at point: Point, in d: DepthView) -> Bool? {
    guard d.camera.sane, d.lens.calibrated, (1...8192).contains(d.width),
      (1...8192).contains(d.height), d.metres.count == d.width * d.height
    else { return nil }
    let a = point - d.camera.position
    let z = (a * d.camera.rotate(Point(0, 0, -1))).sum()
    guard z > 0.35, z <= 5 else { return nil }
    let u = d.lens.cx + d.lens.fx * (a * d.camera.rotate(Point(1, 0, 0))).sum() / z
    let v = d.lens.cy - d.lens.fy * (a * d.camera.rotate(Point(0, 1, 0))).sum() / z
    guard (0..<1).contains(u), (0..<1).contains(v) else { return nil }
    let range = Double(d.metres[Int(v * Double(d.height)) * d.width + Int(u * Double(d.width))])
    return range > 0 && abs(range - z) < Key.size
  }

  init(
    origin: Point, tip: Point, key: Key, now: Double, speed: Double,
    cause: RoomInterruptions.Cause = .unavailable
  ) {
    self.origin = origin
    self.tip = tip
    self.key = key
    self.speed = speed
    self.began = now
    self.cause = cause
  }

  static func permits(
    _ cause: RoomInterruptions.Cause, approach: Bool,
    supported: Bool, canReturn: Bool
  ) -> Bool {
    // Missing depth on a prospective leg or sparse landmarks at the
    // next bearing. Never a missing lock, blind current view or cut home.
    (cause == .unavailable || cause == .landmarks) && approach && supported && canReturn
  }

  static func options(from p: Point, lookingAt cell: Key, home: Point) -> [Point] {
    let ray = cell.centre - p
    let side = Point(-ray.z, 0, ray.x)
    guard side.length > 0.05 else { return [] }
    let d = side * (0.15 / side.length)
    return [p + d, p - d].sorted { ($0 - home).length < ($1 - home).length }
  }

  mutating func next(from p: Point, now: Double, resolved: Bool = false) -> Point? {
    guard (0..<8).contains(now - began) else { return nil }
    if speed == 0 { return resolved ? nil : origin }
    if resolved || (tip - p).length < 0.025 || now - began >= 4 { reversing = true }
    if reversing && (origin - p).length < 0.025 { return nil }
    return reversing ? origin : tip
  }
}

extension RoomBaseline {
  /// Prefer a gap actually inside the current frustum. Everything behind
  /// the lens is deferred to a different bearing, never probed blind.
  static func target(
    from p: Point, to q: Point, yaw: Double, pitch: Double, box: Point, map: Volume,
    attempts: RoomAttempts
  ) -> Key? {
    let forward = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
    let steps = max(1, Int(ceil((q - p).length / (Key.size / 2))))
    var best: Key?
    var score = 0.0
    for n in 1...steps {
      let point = p + (q - p) * (Double(n) / Double(steps))
      let lo = Key(point - box)
      let hi = Key(point + box)
      for x in lo.x...hi.x {
        for z in lo.z...hi.z {
          for y in lo.y...hi.y {
            let key = Key(x, y, z)
            let ray = key.centre - p
            guard ray.length > 0.35 else { continue }
            let cosine = (ray * forward).sum() / ray.length
            guard cosine > 0.94, cosine > score, map.state(key) != .free,
              map.space.allows(key.centre.flat, margin: Key.size / sqrt(2)),
              attempts.available(key, from: p)
            else { continue }
            score = cosine
            best = key
          }
        }
      }
    }
    return best
  }
}
