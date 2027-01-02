import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneSupport

/// The boxes as the triangles a scan would have, turned and moved as a phone would leave them.
func scanned(_ world: SimulatedWorld, turned angle: Double = 0.5, without top: Bool = false) -> ScannedSurface {
  var corners = [SIMD3<Float>]()
  var colours = [UInt32]()
  for (n, box) in world.boxes.enumerated() {
    if top, box.low.y > 2 { continue }
    for axis in 0..<3 {
      let (i, j) = ((axis + 1) % 3, (axis + 2) % 3)
      for end in [box.low, box.high] {
        // Nobody scans the floor from below.
        if axis == 1, end.y < -0.01 { continue }
        let four = [(false, false), (true, false), (true, true), (false, true)].map { u, v in
          var p = end
          p[i] = (u ? box.high : box.low)[i]
          p[j] = (v ? box.high : box.low)[j]
          return SIMD3<Float>(
            World(p.x * cos(angle) - p.z * sin(angle) + 7, p.y - 1.3, p.x * sin(angle) + p.z * cos(angle) - 4))
        }
        corners += [0, 1, 2, 0, 2, 3].map { four[$0] }
        colours += Array(repeating: [0xc8a27a, 0x8899aa, 0x6f8f5f, 0xb4553a][n % 4], count: 2)
      }
    }
  }
  let all = colours
  return ScannedSurface(corners: corners) { i, _, _ in all[i] }
}

/// Little-endian: the number of triangles, then for each three corners and three colours.
func scan(file: String) throws -> ScannedSurface {
  let data = try Data(contentsOf: URL(fileURLWithPath: file))
  func word(_ at: Int) -> UInt32 { data.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: at, as: UInt32.self) } }
  let count = Int(word(0))
  var corners = [SIMD3<Float>]()
  var colours = [UInt32]()
  for i in 0..<count {
    for k in 0..<3 {
      let at = 4 + i * 48 + k * 12
      corners.append(SIMD3(Float(bitPattern: word(at)), Float(bitPattern: word(at + 4)), Float(bitPattern: word(at + 8))))
      colours.append(word(4 + i * 48 + 36 + k * 4))
    }
  }
  let all = colours
  return ScannedSurface(corners: corners) { i, s, t in all[3 * i + (s > 0.5 ? 1 : t > 0.5 ? 2 : 0)] }
}

func rehearsal(_ home: Int, file: String?) throws -> Rehearsal {
  if let file { return try Rehearsal(SimulatedWorld(try scan(file: file))) }
  guard home >= 100 else { return try Rehearsal(home: home) }
  var world = SimulatedWorld(home: home - 100)
  world.furnish()
  return try Rehearsal(SimulatedWorld(scanned(world)))
}

@Test(arguments: [false, true]) func aScanBecomesARoomToFlyIn(withoutCeiling: Bool) throws {
  let home = SimulatedWorld(home: 0)
  let world = try SimulatedWorld(scanned(home, without: withoutCeiling))
  let outline = world.space.outline
  let real = home.space.outline
  let (width, depth) = (outline[2].x - outline[0].x, outline[2].y - outline[0].y)
  let (w, d) = (real[2].x - real[0].x, real[2].y - real[0].y)
  // Turned by a quarter it is the same room.
  let asIs = abs(width - w) + abs(depth - d)
  let quarter = abs(width - d) + abs(depth - w)
  #expect(min(asIs, quarter) < 0.5)
  if !withoutCeiling { #expect(abs(world.space.ceiling - home.space.ceiling) < 0.15) }
  // What the real drone needs around it to take off.
  #expect((world.scanned?.widestSpot()?.reach ?? 0) > 1.31)
  #expect(world.clearance(at: World(0, 1.2, 0), halfExtents: World(0.14, 0.05, 0.14)) > 0.4)
  let place = try SimulatedPlace(world)
  #expect(abs(place.room.floor) < 0.06)
}

@Test func aRoomWithoutSpaceSaysHowMuchThereIs() throws {
  #expect(throws: ScannedPlaceError.self) { try SimulatedWorld(scanned(SimulatedWorld(home: 0)), reach: 5) }
  #expect(throws: ScannedPlaceError.empty) { try SimulatedWorld(ScannedSurface(corners: []) { _, _, _ in 0 }) }
}

@Test(arguments: [2, 3]) func theNextRoomIsNotPartOfThisOne(home id: Int) throws {
  let home = SimulatedWorld(home: id)
  let door = try #require(home.doorway)
  let outline = try SimulatedWorld(scanned(home)).space.outline
  let walls = home.boxes.map { ($0.low, $0.high) }
  let wide = walls.map { $0.1.x }.max()! - walls.map { $0.0.x }.min()! - 0.24
  let (near, far) = (walls.map { $0.1.z }.max()! - 0.12, walls.map { $0.0.z }.min()! + 0.12)
  let size = [outline[2].x - outline[0].x, outline[2].y - outline[0].y].sorted()
  let fits = [near - door.z, door.z - far].contains { depth in
    zip(size, [wide, depth].sorted()).allSatisfy { abs($0 - $1) < 0.3 }
  }
  #expect(fits, "\(size) of \(wide) x \(near - door.z), \(door.z - far)")
}
