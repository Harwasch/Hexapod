import DroneKit
import Foundation

/// Photographic estimates only. A positive depth endpoint describes a
/// subject, never proof of air. The scorer independently measures coverage.
struct RoomPatch {
  enum Kind: Int { case floor, side, ceiling }
  let point: Point
  let kind: Kind
  var wide: Sight?
  var fine: Sight?

  func pixel(from p: Point, lens: Lens) -> Double {
    let r = point - p
    // A side-facing patch has no measured normal. Use its best possible
    // incidence on a vertical plane. This makes the estimate optimistic.
    let incidence: Double
    switch kind {
    case .floor: incidence = -r.y
    case .side: incidence = hypot(r.x, r.z)
    case .ceiling: incidence = r.y
    }
    guard r.sane, r.length >= 0.35, incidence > 0, lens.fx > 0 else { return .infinity }
    return (r * r).sum() / (3840 * lens.fx * incidence)
  }

  mutating func record(from p: Point, lens: Lens) {
    let gsd = pixel(from: p, lens: lens)
    guard gsd <= 0.01 else { return }
    let ray = (point - p) / (point - p).length
    if wide == nil { wide = Sight(direction: ray) }
    wide?.see(ray)
    if gsd <= 0.0025 {
      if fine == nil { fine = Sight(direction: ray) }
      fine?.see(ray)
    }
  }
}

struct RoomCircuit {
  private(set) var patches = [RoomPatch]()
  private var lastPicture = -Double.infinity
  private var lastPosition: Point?
  private var lastAxis: Point?
  private var refreshAt = 0

  mutating func refresh(_ survey: Survey, after completed: Int) {
    guard completed >= refreshAt else { return }
    refreshAt = completed + 3
    let map = survey.volume
    let old = Dictionary(uniqueKeysWithValues: patches.map { (Key($0.point / 2), $0) })
    var bins = Set<Key>()
    patches = []
    for p in survey.surfaces.measuredPoints where p.sane && map.scans(p)
      && map.space.allows(p.flat, margin: 0)
    {
      let key = Key(p / 2)
      guard bins.insert(key).inserted else { continue }
      let kind: RoomPatch.Kind = p.y < map.padHeight + Key.size ? .floor
        : p.y > map.space.ceiling - Key.size ? .ceiling : .side
      if let previous = old[key], (previous.point - p).length < Key.size {
        patches.append(previous)
      } else {
        patches.append(RoomPatch(point: p, kind: kind))
      }
    }
  }

  mutating func observe(_ camera: Pose, picture: Double, lens: Lens, map: Volume) {
    guard camera.sane, picture.isFinite, picture > lastPicture else { return }
    let p = camera.position
    let front = camera.rotate([0, 0, -1])
    if let lastPosition, let lastAxis, (lastPosition - p).length < 0.06,
      (lastAxis * front).sum() > 0.995 { return }
    lastPosition = p
    lastAxis = front
    lastPicture = picture
    let right = camera.rotate([1, 0, 0]), up = camera.rotate([0, 1, 0])
    for i in patches.indices where patches[i].fine?.covered != true {
      let point = patches[i].point
      if Parallax.visible(point - p, front: front, right: right, up: up, lens: lens),
        Parallax.unobstructed(p, point, map: map)
      {
        patches[i].record(from: p, lens: lens)
      }
    }
  }

  // A map-only reach estimate at the measured moving box. Enumerate the
  // connected component, not every position inside the outline. Count
  // two distinct lines of sight even if neither was the first one tested.
  func report(map: Volume, box: Point, start: Point, home: Point, lens: Lens) {
    #if os(Linux)
    guard LegEvent.enabled else { return }
    let grid = Routes(map: map, box: box, from: start, home: home)
    let positions = grid.nodes.map { grid.point($0) }
    var total = [0, 0, 0], coarse = total, close = total
    for patch in patches {
      let k = patch.kind.rawValue
      total[k] += 1
      var wide = [Point](), fine = [Point]()
      var covered = false
      for p in positions {
        let gsd = patch.pixel(from: p, lens: lens)
        guard gsd <= (covered ? 0.0025 : 0.01),
          Parallax.unobstructed(p, patch.point, map: map) else { continue }
        let r = patch.point - p
        let unit = r / r.length
        if !covered {
          if wide.contains(where: { ($0 * unit).sum() <= cos(ParallaxLeg.angle) }) {
            coarse[k] += 1
            covered = true
          }
          wide.append(unit)
        }
        if gsd <= 0.0025 {
          if fine.contains(where: { ($0 * unit).sum() <= cos(ParallaxLeg.angle) }) {
            close[k] += 1
            break
          }
          fine.append(unit)
        }
      }
    }
    let data: [String: [Double]] = [
      "total": total.map(Double.init), "coarse": coarse.map(Double.init),
      "close": close.map(Double.init), "box": [box.x, box.y], "nodes": [Double(positions.count)],
    ]
    if let json = try? JSONEncoder().encode(data) {
      try? FileHandle.standardError.write(contentsOf: Data("room ".utf8) + json + Data([10]))
    }
    #endif
  }
}

extension RoomCircuit {
  /// Replan one edge of a closed tour at a time. A connector to the
  /// other height must also buy a photograph. Only the actual exposure
  /// updates the next auction, never the predicted endpoint.
  func next(
    from p: Point, camera: Pose, axis: Point, tilt: Double, home: Point, box: Point,
    survey: Survey, profile: DroneProfile, sweep: BrakeSweep, spread: MotionSpread,
    remaining: Double, price: Double, excluded: [Point], previous: Point?
  ) -> ParallaxLeg? {
    let map = survey.volume, lens = profile.lens
    guard !patches.isEmpty, p.sane, camera.sane, axis.sane, abs(axis.length - 1) < 1e-6,
      RoomReturn(from: p, home: home, box: box, map: map) != nil else { return nil }
    let other = Point(-axis.z, 0, axis.x)
    let vertical = Point(0, p.y < home.y + Key.size ? 1 : -1, 0)
    var winner: ParallaxLeg?
    let subjects = patches.filter {
      $0.fine?.covered != true && Parallax.unobstructed(camera.position, $0.point, map: map)
    }
    guard !subjects.isEmpty else { return nil }
    for direction in [axis, -axis, other, -other, vertical] {
      let cap = sweep.speed(along: direction, request: 0.2, in: map)
      let climb = direction.y != 0
      let normal = atan2(direction.z, direction.x)
      let bearings = climb ? [camera.yaw, camera.yaw + .pi / 2, camera.yaw - .pi / 2]
        : [normal, normal + .pi, camera.yaw]
      for speed in MotionSpread.speeds where cap >= speed {
        var corridor = spread.price(sweep, speed: speed)
        for i in 0..<3 { corridor.box[i] = max(corridor.box[i], box[i]) }
        let length = map.freeTravel(
          from: p, along: direction, halfExtents: corridor.box, limit: 1.52)
        let steps = climb ? [4, 5] : [4, 6, 8, 10, 12, 14, 16, 18]
        for step in steps {
          let distance = Double(step) * Key.size / 2
          if distance + corridor.stop > length { break }
          let end = p + direction * distance
          guard excluded.allSatisfy({ ($0 - end).length > Routes.spacing }),
            previous.map({ ($0 - end).length > Routes.spacing }) ?? true,
            corridor.permits(from: p, to: end, in: map),
            let reserve = RoomReturn(from: end, home: home, box: box, map: map),
            RoomReturn(from: end + direction * corridor.stop, home: home, box: box, map: map) != nil
          else { continue }
          let finish = camera.position + direction * (distance - ParallaxLeg.arrival)
          var gains = [(Point, Double)]()
          for patch in subjects {
            var predicted = patch
            predicted.record(from: camera.position, lens: lens)
            predicted.record(from: finish, lens: lens)
            let coarse = patch.wide?.covered != true && predicted.wide?.covered == true
            let close = predicted.fine?.covered == true
            guard coarse || close, Parallax.unobstructed(finish, patch.point, map: map) else {
              continue
            }
            // The floor plan is also the basis for the horizontal detail
            // pass. Prefer it, without excluding upper walls and ceilings.
            let weight = patch.kind == .floor ? 2.0 : 1.0
            gains.append((patch.point, weight * ((coarse ? 1 : 0) + (close ? 0.7 : 0))))
          }
          guard !gains.isEmpty else { continue }
          for yaw in bearings {
            let right = Point(cos(yaw), 0, sin(yaw))
            let rotation = abs(wrapped(yaw - camera.yaw))
            for pitch in [-0.26, 0, 0.31, -0.41] where profile.gimbalRange.contains(pitch) {
              let front = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
              let up = right.cross(front)
              var points = [Point]()
              var gain = 0.0
              for (subject, value) in gains {
                guard Parallax.visible(subject - camera.position, front: front, right: right,
                        up: up, lens: lens),
                  Parallax.visible(subject - finish, front: front, right: right, up: up, lens: lens)
                else { continue }
                points.append(subject)
                gain += value
              }
              guard gain > 0 else { continue }
              let settle = DriftControl.timeout
              let seconds = settle + distance / speed + max(rotation / 0.34, abs(tilt - pitch) / 0.35)
              guard gain / seconds > (winner?.score ?? 0) else { continue }
              let support = survey.landmarks.visible(from: end, yaw: yaw, pitch: pitch, lens: lens)
              let recovery = 4.5 * (1 - min(1, max(0, support.score)))
              let cost = seconds + recovery
              let score = gain / cost
              guard score > (winner?.score ?? 0),
                FlightBudget.canSurvey(remaining: remaining, returnSeconds: max(price, reserve.seconds),
                  detour: cost) else { continue }
              winner = ParallaxLeg(start: p, end: end, aim: finish + front * 2,
                pitch: pitch, speed: speed, score: score, samples: points,
                corridor: corridor, bearing: yaw)
            }
          }
        }
      }
    }
    return winner
  }
}
