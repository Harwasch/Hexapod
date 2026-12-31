import DroneKit
import Foundation
import Testing

let square: [SIMD2<Double>] = [[0,0],[10,0],[10,10],[0,10]]
func proposal(_ id: String = "yard", _ points: [SIMD2<Double>] = square, error: Double = 0.2) -> AreaProposal {
  AreaProposal(id: id, name: id, source: .drawn, outline: points, error: error)
}
func press(_ p: AreaProposal) -> Area { p.confirmedByPersonPress(shown: p, at: 1)! }

@Test func binding() throws {
  let p = proposal(), area = press(p)
  for bad in [proposal("other"), proposal(error: 0), proposal("yard", square.reversed())] {
    #expect(bad.confirmedByPersonPress(shown: p, at: 1) == nil)
  }
  let data = try JSONEncoder().encode(area)
  #expect(try JSONDecoder().decode(Area.self, from: data) == area)
  var json = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
  json["proposal"] = try JSONSerialization.jsonObject(with: JSONEncoder().encode(proposal(error: 0)))
  let changed = try JSONDecoder().decode(Area.self, from: JSONSerialization.data(withJSONObject: json))
  #expect(changed.confirmedAt == nil)
  for bad in [proposal("a", []), proposal(error: .nan), proposal("b", [[0,0],[5,5],[0,5],[2,0]]),
    proposal("c", [[0,0],[5,0],[1,0],[1,1]]), proposal("d", [[0,0],[1,1],[.nan,0]])] {
    #expect(!bad.isValid)
  }
}

@Test func sweep() {
  let yard = press(proposal()), wall = press(proposal("wall", [[4,4],[6,4],[6,6],[4,6]]))
  let m = Mission(scan: [yard], mayFly: [yard], avoid: [wall], heightLimit: 5)
  let h = SIMD3<Double>(0.3,0.1,0.4)
  #expect(m.allows([1,1,5], halfExtents: h))
  for p: SIMD3<Double> in [[0.7,1,1],[1,4.9,1],[3.3,1,5],[5,1,5],[.nan,1,1]] {
    #expect(!m.allows(p, halfExtents: h))
  }
  #expect(!m.allows(from: [1,1,5], to: [9,1,5], halfExtents: h))
  #expect(!Mission(scan: [yard], mayFly: [yard], avoid: [Area(wall.proposal)], heightLimit: 5)
    .allows([1,1,1], halfExtents: h))
}

@Test func volumesAndConcavity() {
  let room = press(AreaProposal(id: "room", name: "Room", source: .plan, outline:
    [[0,0],[6,0],[6,6],[4,6],[4,2],[2,2],[2,6],[0,6],[0,0]],error: 0.1,floor: 1,ceiling: 3))
  let air = Mission(scan: [room], mayFly: [room], heightLimit: 4)
  let h = SIMD3<Double>(repeating: 0.1)
  #expect(air.allows([1,2,5], halfExtents: h))
  #expect(air.allows([5,2,5], halfExtents: h))
  #expect(!air.allows(from: [1,2,5], to: [5,2,5], halfExtents: h))
  for y in [1.2, 2.8, .nan, .infinity] {
    #expect(!air.allows([1,y,5], halfExtents: h))
  }
  for invalid: SIMD3<Double> in [[.nan,0,0],[1,-1,0],[0,0,.infinity]] {
    #expect(!air.allows([1,2,5], halfExtents: invalid))
  }
  let yard = press(proposal())
  let restricted = Mission(scan: [yard],mayFly: [yard],avoid: [room],heightLimit: 6)
  #expect(!restricted.allows([1,3.2,5], halfExtents: h))
  #expect(restricted.allows([1,3.5,5], halfExtents: h))
  #expect(!restricted.allows(from: [1,0,5], to: [1,4,5], halfExtents: h))
}
