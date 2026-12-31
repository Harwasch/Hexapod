import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func padRequiresAllTheWayBack() throws {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let h = Point(0.24, 0.20, 0.24)
  let home = Point(0, 1.26, 0)
  let far = Point(1.2, 1.62, 0)
  let near = Point(0.32, 1.62, 0)
  let above = Point(0, 1.62, 0)
  map.pad.insert(Key(world.launch.position).column)
  for x: Int32 in -3...12 {
    for z: Int32 in -3...3 {
      for y: Int32 in 8...13 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(!map.clear(far, home, h))
  let command = try #require(map.alignPad(from: near, home: home, box: h))
  #expect(command.phase == .goHome && command.velocity.x < 0 && command.velocity.length <= 0.16)
  #expect(command.turn == 0)
  #expect(map.alignPad(from: above, home: home, box: h) == nil)
  #expect(map.alignPad(from: far, home: home, box: h) == nil)
  #expect(map.alignPad(from: near, home: home, box: Point(repeating: .nan)) == nil)
  map.mark(Key(above), solid: true)
  #expect(map.alignPad(from: near, home: home, box: h) == nil)
}
