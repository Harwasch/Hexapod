import DroneKit
import DroneMission
import Foundation
import Testing
private struct Grid: MissionMap {
  var step = 1.0
  var cells: [MissionCell] = []
  mutating func add(_ x: Int, _ z: Int, _ level: Int = 0, roof: Bool = true,
    passage: MissionCell.Passage? = nil)
  {
    cells.append(MissionCell(x: x, z: z, level: level, lower: 1, upper: 2, roof: roof,
      coverage: 0.25, batteryPercent: 1, passage: passage))
  }
}

@Test func discovery() {
  var map = Grid(), cutter = AreaDiscovery()
  for x in 0...6 where x != 3 { for z in 0...2 { map.add(x,z) } }
  map.add(3,1)
  let first = cutter.discover(map)
  #expect(first.count == 2 && first.allSatisfy { $0.kind == .doorway })
  map.add(-1,0)
  map.add(1,1,1)
  map.add(7,1,roof: false)
  map.cells.reverse()
  let grown = cutter.discover(map)
  #expect(Set(first.map(\.id)).isSubset(of: Set(grown.map(\.id))))
  #expect(Set(grown.map(\.kind)) == [.level,.ground,.building,.doorway])
  map.add(9,1,roof: false)
  map.add(8,1,roof: false, passage: .gate)
  #expect(cutter.discover(map).contains { $0.kind == .gate })
  map.add(8,1)
  #expect(cutter.discover(map).isEmpty)
}

@Test func courtyardKeepsUnknownIslandClosed() {
  var map = Grid(), cutter = AreaDiscovery()
  for x in 0..<7 {
    for z in 0..<7 where x != 3 || z != 3 { map.add(x,z,roof: false) }
  }
  let ground = cutter.discover(map)
  #expect(ground.count > 1)
  #expect(ground.map(\.batteryPercent).reduce(0,+) == 48)
  for region in ground {
    let ring = region.area.outline
    let spansX = ring.map(\.x).min()! < 3.5 && ring.map(\.x).max()! > 3.5
    let spansZ = ring.map(\.y).min()! < 3.5 && ring.map(\.y).max()! > 3.5
    #expect(!spansX || !spansZ)
  }
}
