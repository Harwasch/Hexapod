import DroneKit
import Foundation

/// Camera choices only. No hint here is a clearing vote or route permission.
enum RoomLook {
  /// Identify the same unsupported wall across repeated complete searches.
  struct Shortage {
    private var start = 0.0
    private var message: String?
    mutating func update(yaw: Double?, now: Double) -> String? {
      let next = yaw.map { RoomLook.hint(yaw: $0) }
      if message != next {
        message = next
        start = now
      }
      return now - start >= 12 ? message : nil
    }
  }
  static func probe(_ raw: String?) -> Double? {
    guard let raw, let cm = Int(raw), [0, 5, 10, 20].contains(cm) else { return nil }
    return Double(cm) / 100
  }

  static func hint(yaw: Double) -> String {
    let wall: String
    if abs(cos(yaw)) >= abs(sin(yaw)) {
      wall = cos(yaw) > 0 ? "wall ahead of the pad" : "wall behind the pad"
    } else {
      wall = sin(yaw) > 0 ? "right wall" : "left wall"
    }
    return "Add a print on the " + wall
  }

  static func slack(distance: Double, surface: Double, bound: Double, relative: Double) -> Double {
    surface * (1 - 2 * relative) - bound - distance
  }

  /// Optimistic upper bound using the confirmed shell. A real object
  /// can be much nearer. Recompute with every observation.
  static func likely(_ key: Key, from p: Point, room: RoomTour, map: Volume) -> Bool {
    let d = key.centre - p
    guard d.length >= Key.size else { return false }
    var end = 12.0
    for i in 0..<3 where abs(d[i]) > 1e-6 {
      let limit = d[i] > 0 ? room.high[i] : room.low[i]
      end = min(end, (limit - p[i]) * d.length / d[i])
    }
    return slack(
      distance: d.length, surface: end, bound: map.captureBound, relative: map.rangeError) > 0
  }

  /// Leave a border for matching the target. It must not contribute to
  /// support itself. Remove its entire 4 x 3 region, even if the landmark
  /// is much further away on that bearing.
  static func separate(ray: Point, view: RoomView, field: LandmarkField, lens: Lens)
    -> LandmarkField.Support?
  {
    let angle = view.yaw
    let pitch = view.pitch
    let right = Point(cos(angle), 0, sin(angle))
    let front = Point(sin(angle) * cos(pitch), sin(pitch), -cos(angle) * cos(pitch))
    let up = right.cross(front)
    func region(_ d: Point, margin: Double) -> Int? {
      let z = (d * front).sum()
      guard z > 0 else { return nil }
      let u = lens.cx + lens.fx * (right * d).sum() / z
      let v = lens.cy - lens.fy * (up * d).sum() / z
      guard u >= margin, u < 1 - margin, v >= margin, v < 1 - margin else { return nil }
      return Int(u * 4) + 4 * Int(v * 3)
    }
    guard let target = region(ray, margin: 0.10) else { return nil }
    return field.visible(
      from: view.position, yaw: angle, pitch: pitch, lens: lens,
      include: { region($0 - view.position, margin: 0) != target })
  }

  /// Six tracker regions cap confidence at 6/8 before image loss.
  /// Our independent landmark bins predict spread, never confidence.
  static func enough(_ support: LandmarkField.Support?) -> Bool {
    guard let support else { return false }
    return support.established && support.cells >= 7
  }

  static func choose(
    ray: Point, from p: Point, yaw: Double, pitch: Double, range: ClosedRange<Double>,
    field: LandmarkField, lens: Lens
  ) -> RoomView? {
    guard ray.length > 0.05 else { return nil }
    let bearing = atan2(ray.x, -ray.z)
    let elevation = asin(ray.y / ray.length)
    var score = -Double.infinity
    var best: RoomView?
    for angle in [yaw, bearing, bearing - 0.28, bearing + 0.28, bearing - 0.52, bearing + 0.52] {
      for delta in [0.0, 0.18, -0.18, 0.34, -0.34] {
        let level = elevation + delta
        guard range.contains(level) else { continue }
        let view = RoomView(node: -1, position: p, yaw: wrapped(angle), pitch: level)
        guard let s = separate(ray: ray, view: view, field: field, lens: lens), enough(s) else {
          continue
        }
        let value = Double(s.cells) + Double(s.count) / 24 - abs(level) - abs(wrapped(angle - yaw))
        guard value > score,
          RoomFlight.supports(view, from: p, yaw: yaw, pitch: pitch, field: field, lens: lens)
        else { continue }
        best = view
        score = value
      }
    }
    return best
  }
}
