import Foundation
import Testing

@testable import AppSupport

@Test func blockChoiceMatchesEverySharedCase() throws {
  struct Row: Decodable {
    let parent: Int
    let error, bytes: Double
    let box: [Double]
  }
  struct Camera: Decodable {
    let view: BlockChoice.View
    let loaded: Set<Int>
  }
  struct Expected: Decodable {
    let want, draw: [BlockChoice.Pick]
    let held, worst: Double
  }
  struct Case: Decodable {
    let models: [Camera]
    let room, target: Double
    let choice: Expected
  }
  struct Fixture: Decodable {
    let blocks: [Row]
    let cases: [Case]
  }

  let file = try #require(Bundle.module.url(forResource: "blocks-cases", withExtension: "json"))
  let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: file))
  let rows = fixture.blocks
  let blocks = rows.enumerated().map { id, row in
    let b = row.box
    let box = Block.Box(low: SIMD3(b[0], b[1], b[2]), high: SIMD3(b[3], b[4], b[5]))
    return Block(id: id, parent: row.parent, children: rows.indices.filter { rows[$0].parent == id },
      error: row.error, box: box, geometry: row.bytes, pictures: [], start: 0, length: 1)
  }
  #expect(fixture.cases.contains { $0.choice.held > $0.target })
  #expect(fixture.cases.contains { $0.choice.held == 0 && $0.choice.want.count > 20 })
  for (index, c) in fixture.cases.enumerated() {
    let models = c.models.map { camera in
      BlockChoice.Model(blocks: blocks, view: camera.view, cost: { $0.geometry }, loaded: { camera.loaded.contains($0) })
    }
    let made = BlockChoice.choose(models, room: c.room, target: c.target)
    #expect(made.want == c.choice.want, "Case \(index)")
    #expect(made.draw == c.choice.draw, "Case \(index)")
    #expect(abs(made.held - c.choice.held) <= 1e-6, "Case \(index)")
    #expect(abs(made.worst - c.choice.worst) <= 1e-6, "Case \(index)")
  }
}

struct BlockChoiceTests {
  let blocks: [Block]
  let everything: Set<Int>
  let mb = Double(1 << 20)

  init() throws {
    blocks = try blockFloor()
    everything = Set(blocks.indices)
  }

  private func model(_ x: Double, _ y: Double, _ z: Double, from: Double? = nil,
    loaded: Set<Int> = []) -> BlockChoice.Model {
    let planes = from.map { [SIMD4(1, 0, 0, -$0)] } ?? []
    let view = BlockChoice.View(eye: SIMD3(x, y, z), planes: planes, pixels: 1000)
    return .init(blocks: blocks, view: view, cost: { [mb] _ in mb }, loaded: { loaded.contains($0) })
  }

  @Test func startsWithTheWholeThenTheNearestPart() throws {
    let result = BlockChoice.choose([model(1, 1, 1)], room: 1000 * mb, target: 1)
    #expect(result.want.first == .init(model: 0, id: 0))
    #expect(result.draw.isEmpty)
    let first = blocks[try #require(result.want.dropFirst().first).id].box
    let centre = (first.low + first.high) / 2
    #expect(centre.x == 4 && centre.z == 4)
    var seen = Set<Int>()
    for pick in result.want {
      let parent = blocks[pick.id].parent
      if parent >= 0 { #expect(seen.contains(parent)) }
      seen.insert(pick.id)
    }
  }

  @Test func isSharperNearThanFar() throws {
    let result = BlockChoice.choose([model(1, 0.5, 1, loaded: everything)], room: 1000 * mb, target: 1)
    #expect(result.held == 0)
    #expect(result.worst <= 1)
    let drawn = result.draw.map { blocks[$0.id] }
    let near = try #require(drawn.first { $0.box.low.x == 0 && $0.box.low.z == 0 })
    let far = try #require(drawn.first { $0.box.high.x == 16 && $0.box.high.z == 16 })
    #expect(near.error < far.error)
  }

  @Test func reportsWhatTheSharedBudgetHeldBack() {
    let scan = model(1, 0.5, 1, loaded: everything)
    let all = BlockChoice.choose([scan], room: 1000 * mb, target: 1).want.count
    #expect(all > 47)
    for room in [1, 5, 9, 20, 47, all - 1] {
      let result = BlockChoice.choose([scan], room: Double(room) * mb, target: 1)
      #expect(result.want.count <= room)
      #expect(result.held > 1)
    }
    let two = BlockChoice.choose([scan, scan], room: 20 * mb, target: 1)
    #expect(two.want.count <= 20)
    #expect(BlockChoice.choose([scan], room: 0, target: 1).want == [.init(model: 0, id: 0)])
  }

  @Test func coversTheWholeExactlyOnceWhateverHasArrived() {
    var seed = 7
    func random() -> Double {
      seed = (seed * 16807) % 2147483647
      return Double(seed) / 2147483647
    }
    for _ in 0..<200 {
      var loaded: Set<Int> = [0]
      for b in blocks where loaded.contains(b.parent) && random() < 0.7 { loaded.insert(b.id) }
      let scan = model(random() * 16, 0.3 + random() * 2, random() * 16, from: random() * 8, loaded: loaded)
      let draw = BlockChoice.choose([scan], room: random() * 200 * mb, target: 1).draw
      let drawn = Set(draw.map(\.id))
      var area = 0.0
      for pick in draw {
        let b = blocks[pick.id]
        let side = b.box.high - b.box.low
        area += side.x * side.z
        #expect(loaded.contains(b.id))
        var up = b.parent
        while up >= 0 {
          #expect(!drawn.contains(up))
          up = blocks[up].parent
        }
      }
      #expect(area == 256)
    }
  }

  @Test func readsWhatIsInSightFirst() throws {
    let result = BlockChoice.choose([model(8, 1, 8, from: 8)], room: 40 * mb, target: 1)
    let level = result.want.map { blocks[$0.id].box }.filter { $0.high.x - $0.low.x == 4 }
    #expect(try #require(level.first).high.x >= 8)
    #expect(level.filter { $0.low.x >= 8 }.count * 2 >= level.count)
  }

  @Test func aSmallStepDoesNotSwapPartsBackAndForth() {
    var loaded = Set<Int>()
    func load(_ x: Double) -> Int {
      let scan = model(x, 1, 8, loaded: loaded)
      let before = loaded
      loaded = Set(BlockChoice.choose([scan], room: 21 * mb, target: 1).want.map(\.id))
      return loaded.subtracting(before).count
    }
    _ = load(7.9)
    for i in 0..<20 { #expect(load(i % 2 == 0 ? 8.1 : 7.9) == 0) }
  }

  @Test func returnsToTheParentImmediately() {
    let result = BlockChoice.choose([model(0, 400, 0, loaded: everything)], room: 1000 * mb, target: 1)
    #expect(result.draw == [.init(model: 0, id: 0)])
  }

  @Test func equalSizesKeepSiblingOrderAndTheWebHeapOrder() throws {
    // The four quadrants meet at the eye, and all their children have zero error.
    let scan = BlockChoice.Model(blocks: try blockFloor(2), view: model(8, 1, 8).view,
      cost: { _ in 1 }, loaded: { _ in false })
    let result = BlockChoice.choose([scan], room: 21, target: 1)
    #expect(result.want.map(\.id) == [0, 1, 2, 3, 4, 5, 6, 7, 8, 17, 18, 19, 20, 9, 10, 11, 12, 13, 14, 15, 16])
  }
}
