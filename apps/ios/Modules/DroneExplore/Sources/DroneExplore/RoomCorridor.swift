import Foundation

/// Diagnostics only. Volume.clear always decides. Enumerate the same
/// enclosing half-cell prisms to distinguish a growing hull from new hits.
struct RoomCorridor {
  private var last = [Key: String]()
  private var state = "clear"
  private let kind: String
  init(kind: String = "station") { self.kind = kind }
  var blockers: [Key] { last.keys.filter { last[$0] != "excluded" }.sorted() }
  mutating func sample(map: Volume, p: Point, home: Point, box: Point, now: Double) {
    guard box.sane, box.min() > 0, box.max() < 5 else { return }
    var closed = [Key: String]()
    let status: String
    let currentRequired = kind != "quote" && !map.fits(p, box)
    if !currentRequired && map.clear(p, home, box) {
      status = "clear"
    } else {
      status = !map.fits(p, box) ? "current" : !map.fits(home, box) ? "pad" : "route"
      let distance = (home - p).length
      let unit = distance > 0 ? (home - p) / distance : Point.zero
      let leaving = Key(p - box)
      let leavingHigh = Key(p + box)
      let end = Key(home - box)
      let endHigh = Key(home + box)
      var s = 0.0
      repeat {
        let a = p + unit * s
        s = min(distance, s + Key.size / 2)
        let b = p + unit * s
        let lo = Key(Point(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)) - box)
        let hi = Key(Point(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)) + box)
        for x in lo.x...hi.x {
          for z in lo.z...hi.z {
            for y in lo.y...hi.y {
              let k = Key(x, y, z)
              if !map.open(k, lifting: false) {
                closed[k] = map.state(k) == .free ? "excluded" : String(describing: map.state(k))
              }
            }
            // Volume.freeTravel permits leaving an existing obstacle
            // below us. The destination still has to pass Volume.fits.
            if !currentRequired, x >= leaving.x, x <= leavingHigh.x, z >= leaving.z,
              z <= leavingHigh.z,
              !(x >= end.x && x <= endHigh.x && z >= end.z && z <= endHigh.z)
            {
              continue
            }
            let bottom = map.obstacleStart(
              Key(x, 0, z), bottom: Key(Point(0, map.space.floor, 0)).y + 2)
            if bottom < lo.y && lo.y - bottom <= 128 {
              for y in bottom..<lo.y where map.state(Key(x, y, z)) == .solid {
                closed[Key(x, y, z)] = "below"
              }
            }
          }
        }
      } while s < distance
    }
    if status != state {
      print("ROOM_CORRIDOR", now, status, box.x, box.y, p.x, p.y, p.z, closed.count, kind)
      state = status
    }
    for k in closed.keys.sorted() where last[k] != closed[k] {
      let ray = k.centre - p
      print(
        "ROOM_CELL", now, k.x, k.y, k.z, closed[k]!, status, box.x, box.y, p.x, p.y, p.z,
        atan2(ray.x, -ray.z), asin(ray.y / max(1e-9, ray.length)), kind)
    }
    for k in last.keys.sorted() where closed[k] == nil {
      print("ROOM_CLEAR", now, k.x, k.y, k.z, map.state(k) == .free ? "free" : "outside", kind)
    }
    last = closed
  }
}
