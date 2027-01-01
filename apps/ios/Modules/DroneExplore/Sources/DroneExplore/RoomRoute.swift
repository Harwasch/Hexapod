import Foundation

struct RoomView {
  let node: Int
  let position: Point
  let yaw, pitch: Double
  var hits = [Int]()

  func independent(of other: RoomView, at p: Point) -> Bool {
    let a = position - p
    let b = other.position - p
    return (a * b).sum() <= cos(.pi / 12) * a.length * b.length
  }

  /// Comparable optimistic clock for both arms, never a battery quote.
  /// Overlap tilt with translation, then finish yaw while stationary.
  func seconds(to b: RoomView, metres: Double, rate: Double) -> Double {
    let move = metres / 0.5
    let delta = abs(yaw - b.yaw)
    let yawLeft = max(0, min(delta, 2 * .pi - delta) - 0.1 * move)
    return max(move + yawLeft / rate, abs(pitch - b.pitch) / 0.35)
  }
}

struct RoomRoute {
  let views: [RoomView]
  let path: [Point]
  let seconds, pairedArea: Double
  var metres: Double { zip(path, path.dropFirst()).reduce(0) { $0 + ($1.0 - $1.1).length } }

  static func order(_ selected: [RoomView], from home: Point, rate: Double) -> [RoomView] {
    func cost(_ a: RoomView, _ b: RoomView) -> Double {
      a.seconds(to: b, metres: (a.position - b.position).length, rate: rate)
    }
    let pad = RoomView(node: 0, position: home, yaw: 0, pitch: 0)
    var route = [pad]
    var left = selected
    while let p = route.last, !left.isEmpty {
      var best = 0
      var score = Double.infinity
      for i in left.indices {
        let t = cost(p, left[i])
        if t < score {
          best = i
          score = t
        }
      }
      route.append(left.remove(at: best))
    }
    route.append(pad)
    for _ in 0..<6 {
      var changed = false
      for i in 1..<(route.count - 1) {
        for j in (i + 1)..<min(i + 64, route.count - 1) {
          let a = route[i - 1]
          let b = route[i]
          let c = route[j]
          let d = route[j + 1]
          if cost(a, c) + cost(b, d) < cost(a, b) + cost(c, d) {
            route[i...j].reverse()
            changed = true
          }
        }
      }
      if !changed { break }
    }
    return Array(route.dropFirst().dropLast())
  }
}
