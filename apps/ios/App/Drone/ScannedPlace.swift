import DroneKit
import DroneSimulated
import Foundation

/// A finished model as plain triangles, for a simulated flight in a place that exists.
struct ScannedSurface: Sendable {
  /// Three for each triangle, in metres with Y up.
  var corners: [SIMD3<Float>]
  /// The triangle, and the weights of its second and third corner. Answers 0xRRGGBB.
  var colour: @Sendable (Int, Double, Double) -> UInt32
}

enum ScannedPlaceError: Error, Equatable {
  case empty
  /// No floor with room enough to take off from. The number is the widest there is, in metres.
  case tight(Double)
}

extension SimulatedWorld {
  /// Turned so that its walls run along X and Z, with the floor at zero and the drone on the widest
  /// free piece of it.
  init(_ surface: ScannedSurface, reach needed: Double = 0) throws {
    let count = surface.corners.count / 3
    guard count > 0, count <= 2_000_000 else { throw ScannedPlaceError.empty }
    var flat = [Int: Double]()
    var votes = PlanPoint.zero
    func triangle(_ i: Int, _ turn: PlanPoint = PlanPoint(1, 0)) -> (World, World, World) {
      func at(_ k: Int) -> World {
        let p = World(surface.corners[3 * i + k])
        return World(p.x * turn.x + p.z * turn.y, p.y, p.z * turn.x - p.x * turn.y)
      }
      return (at(0), at(1), at(2))
    }
    var areas = [Double](repeating: 0, count: count)
    for i in 0..<count {
      let (a, b, c) = triangle(i)
      let n = cross(b - a, c - a)
      let area = dot(n, n).squareRoot() / 2
      guard area > 0, area.isFinite else { continue }
      areas[i] = area
      let up = abs(n.y) / (2 * area)
      if up > 0.95 { flat[Int(((a.y + b.y + c.y) / 3 * 20).rounded()), default: 0] += area }
      if up < 0.2 {
        let angle = 4 * atan2(n.z, n.x)
        votes += PlanPoint(cos(angle), sin(angle)) * area
      }
    }
    // The lowest level with a good part of the largest one's surface. Neighbours share a slope.
    func level(_ k: Int) -> Double { (flat[k - 1] ?? 0) + (flat[k] ?? 0) + (flat[k + 1] ?? 0) }
    let most = flat.keys.map(level).max() ?? 0
    let levels = flat.keys.filter { level($0) > 0.3 * most }.sorted()
    guard most > 0, let lowest = levels.first else { throw ScannedPlaceError.empty }
    var floorBin = lowest
    for k in lowest + 1...lowest + 2 where (flat[k] ?? 0) > (flat[floorBin] ?? 0) { floorBin = k }
    let theta = atan2(votes.y, votes.x) / 4
    let turn = PlanPoint(cos(theta), sin(theta))

    var middles = [(World, Double)]()
    var ground = (sum: 0.0, area: 0.0)
    for i in 0..<count where areas[i] > 0 {
      let (a, b, c) = triangle(i, turn)
      let p = (a + b + c) / 3
      middles.append((p, areas[i]))
      if abs(p.y * 20 - Double(floorBin)) < 1.5, abs(cross(b - a, c - a).y) > 1.9 * areas[i] {
        ground = (ground.sum + p.y * areas[i], ground.area + areas[i])
      }
    }
    let floor = ground.area > 0 ? ground.sum / ground.area : Double(floorBin) / 20
    let whole = areas.reduce(0, +)
    // Stray pieces seen through a window don't make the room larger.
    func span(_ axis: Int) -> (Double, Double) {
      let line = middles.sorted { $0.0[axis] < $1.0[axis] }
      var sum = 0.0
      var low = line[0].0[axis], high = line[line.count - 1].0[axis]
      var started = false
      for (p, area) in line {
        sum += area
        if !started, sum > 0.01 * whole { (low, started) = (p[axis], true) }
        if sum > 0.99 * whole {
          high = p[axis]
          break
        }
      }
      return (low, high)
    }
    let (west, east) = span(0), (north, south) = span(2)
    let roof = levels.last { Double($0) / 20 > floor + 1.9 }.map { Double($0) / 20 - floor }
    let ceiling = roof ?? max(2.5, span(1).1 - floor + 0.05)
    guard
      var room = ScannedRoom(
        from: World(west - 0.3, -0.1, north - 0.3), to: World(east + 0.3, ceiling + 0.15, south + 0.3))
    else { throw ScannedPlaceError.empty }
    for i in 0..<count where areas[i] > 0 {
      var (a, b, c) = triangle(i, turn)
      (a.y, b.y, c.y) = (a.y - floor, b.y - floor, c.y - floor)
      room.add(a, b, c) { surface.colour(i, $0, $1) }
    }
    room.finish()
    guard let spot = room.widestSpot() else { throw ScannedPlaceError.tight(0) }
    guard spot.reach >= needed else { throw ScannedPlaceError.tight(spot.reach) }
    // One room at a time: the next one is asked about at its door.
    let walls = room.walls(x: spot.x, z: spot.z, heights: [0.15, 0.25, 0.35].map { ceiling - $0 })
    let (left, right) = (max(west, walls[0] ?? west), min(east, walls[1] ?? east))
    let (back, front) = (max(north, walls[2] ?? north), min(south, walls[3] ?? south))
    room.move(by: World(-spot.x, 0, -spot.z))
    self.init(
      scanned: room,
      space: ScanSpace(
        outline: [(left, back), (right, back), (right, front), (left, front)].map {
          PlanPoint($0.0 - spot.x, $0.1 - spot.z)
        }, floor: 0, ceiling: ceiling, throughDoorways: false),
      ceiling: roof != nil)
  }
}
