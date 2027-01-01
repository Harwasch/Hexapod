import Foundation

/// Fit a plane through the measured pad. Trim height residuals twice to
/// exclude tables and machine tops. This is a framing hint only.
struct RoomGround {
  let pad: Point
  private(set) var slope: Flat = .zero
  init(pad: Point, samples: [Point]) {
    self.pad = pad
    for cutoff in [0.35, 0.12, 0.06] {
      var xx = 0.0
      var xz = 0.0
      var zz = 0.0
      var xy = 0.0
      var zy = 0.0
      for sample in samples where abs(sample.y - height(sample)) <= cutoff {
        let d = sample - pad
        xx += d.x * d.x
        xz += d.x * d.z
        zz += d.z * d.z
        xy += d.x * d.y
        zy += d.z * d.y
      }
      let determinant = xx * zz - xz * xz
      guard determinant > 0.01 else { break }
      let next = Flat(xy * zz - zy * xz, zy * xx - xy * xz) / determinant
      if (next * next).sum() <= 0.04 { slope = next }
    }
  }
  func height(_ p: Point) -> Double { pad.y + ((p - pad).flat * slope).sum() }
}

extension RoomTour {
  func ground(_ sketch: RoomSketch, map: Volume) -> RoomGround {
    let pad = Point(home.x, low.y, home.z)
    let samples = sketch.patches(in: map).filter { $0.normal.y > 0.8 }.map(\.centre)
    return RoomGround(pad: pad, samples: samples)
  }

  /// Price short parallel passes at coarse GSD. Pick the longest complete
  /// returnable prefix across orientations. Charge for the return from
  /// every sample, even though this offline forecast cannot prove it.
  func overview(_ sketch: RoomSketch, map: Volume, seconds: Double) -> RoomRoute? {
    guard wide, profile.gimbalRange.contains(-1.45) else { return nil }
    let plane = ground(sketch, map: map)
    let hints = Set(
      sketch.patches(in: map).filter { $0.centre.y - plane.height($0.centre) > 0.25 }.map {
        Key($0.centre / 2)
      })
    let height = min(9, high.y - low.y - 0.7)
    let step = height * 0.45
    guard step > 0 else { return nil }
    func clear(_ a: Point, _ b: Point) -> Bool {
      guard mission.allows(from: a, to: b, halfExtents: hull) else { return false }
      let count = max(1, Int(ceil((b - a).length / Key.size)))
      for i in 0...count {
        let p = a + (b - a) * (Double(i) / Double(count))
        if p.y < plane.height(p) + hull.y || hints.contains(Key(p / 2))
          || map.state(Key(p)) == .solid
        {
          return false
        }
      }
      return true
    }
    var best: RoomRoute?
    for axis in [0, 2] {
      for sign in [-1.0, 1] {
        for side in [-1.0, 1] {
          var p = home
          p.y = min(high.y - 0.6, plane.height(p) + height)
          var path = [home]
          var views = [RoomView]()
          var spent = 1.45 / 0.35
          var direction = sign
          let cross = 2 - axis
          let yaw = axis == 0 ? Double.pi / 2 : 0
          for _ in 0..<200 {
            let last = path.last!
            guard clear(last, p), clear(p, home) else { break }
            spent += (p - last).length / 0.5 + 0.25
            let total =
              spent + FlightBudget.travel(from: p, path: [home]) + FlightBudget.touchdown + 50
            guard total <= seconds else { break }
            views.append(RoomView(node: views.count, position: p, yaw: yaw, pitch: -1.45))
            path.append(p)
            if views.count > (best?.views.count ?? 0) {
              best = RoomRoute(views: views, path: path + [home], seconds: total, pairedArea: 0)
            }
            var next = p
            next[axis] += step * direction
            if next[axis] < low[axis] + 1 || next[axis] > high[axis] - 1 {
              next = p
              next[cross] += side * height * 1.1
              direction *= -1
            }
            next.y = min(high.y - 0.6, plane.height(next) + height)
            p = next
          }
        }
      }
    }
    return best
  }
}
