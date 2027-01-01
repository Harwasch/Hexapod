import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

private func gallery(width: Int32) -> Volume {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  for x: Int32 in -10...10 {
    for z in -width..<width {
      for y: Int32 in 3...13 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  return map
}

@Test func oneClearCorridorDoesNotBuyAnotherLook() throws {
  let p = Point(0.8, 1.26, 0), home = Point(-0.8, 1.26, 0)
  let box = Point(repeating: 0.29)
  let narrow = gallery(width: 3)
  #expect(narrow.clear(p, home, box))
  #expect(RoomReturn(from: p, home: home, box: box, map: narrow) == nil)
  var wide = gallery(width: 9)
  let pair = try #require(RoomReturn(from: p, home: home, box: box, map: wide))
  #expect(pair.seconds > FlightBudget.travel(from: p, path: [home]) + FlightBudget.touchdown)
  wide.mark(Key(0, 7, 0), solid: true)
  #expect(!wide.clear(p, home, box))
  #expect(pair.survivor(from: p, box: box, map: wide) == [pair.bend, home])
  wide.mark(Key(pair.bend), solid: true)
  #expect(pair.survivor(from: p, box: box, map: wide) == nil)
  #expect(RoomReturn(from: p, home: home, box: .zero, map: wide) == nil)
}
