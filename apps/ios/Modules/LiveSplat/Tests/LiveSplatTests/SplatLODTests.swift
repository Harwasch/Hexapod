import Foundation
import Testing
@testable import LiveSplat

private func camera(_ z: Float, x: Float = 0, height: Float = 1000) -> SplatView {
  SplatView(eye: SIMD3(x,0,z), right: SIMD3(1,0,0), up: SIMD3(0,1,0), back: SIMD3(0,0,1),
    focal: SIMD2(1,1), size: SIMD2(height,height), far: 10000)
}

@Test func lodRefinesNearestVisibleChunksWithoutHoles() throws {
  let file = tempCache()
  defer { try? FileManager.default.removeItem(at: file) }
  let tree = try SplatTree.build(at: file, leafSize: 8) { emit in
    for z: Float in [-4,-1] {
      for x: Float in [-0.5,0.5] {
        for _ in 0..<8 { try emit(testPoint(SIMD3(x,0,z))) }
      }
    }
  }
  #expect(tree.select(camera(0), budget: 32).count == 32)
  #expect(tree.select(camera(0, x: 50), budget: 32).count == 0)
  #expect(tree.select(camera(-5), budget: 32).count == 0)
  #expect(tree.select(camera(500), budget: 32).count == 4)
  #expect(tree.select(camera(0), budget: 4).count == 4)
  #expect(tree.select(camera(0), budget: 3).count == 0)
  #expect(tree.select(camera(-2), budget: 32).count == 16)
}

@Test func memoryIncludesAllResidentOrdersScratchAndHeadroom() {
  let available = 2 << 30
  let limit = SplatBudget.capacity(available: available, maxBuffer: 512 << 20)
  #expect(limit >= 10_000_000)
  #expect(SplatBudget.bytes(limit) <= available / 2)
  #expect(SplatBudget.capacity(available: 128 << 20, maxBuffer: 512 << 20) == 0)
  #expect(SplatBudget.capacity(available: available, maxBuffer: 1 << 20) <= 32768)
  var budget = SplatBudget(capacity: limit)
  #expect(budget.target == limit)
  for _ in 0..<4 { budget.record(seconds: 2.0 / 60, drawn: limit) }
  let reduced = budget.target
  #expect(reduced < limit)
  for _ in 0..<60 { budget.record(seconds: 0.005, drawn: reduced) }
  #expect(budget.target > reduced && budget.target <= limit)
}

@Test func subThresholdMotionAccumulatesAgainstPublishedPose() {
  let original = camera(0)
  #expect(!camera(0.001).needsSort(after: original))
  #expect(camera(0.05).needsSort(after: original))
  #expect(camera(0,height: 2000).needsSort(after: original))
  var rotated = original
  rotated.back = SIMD3(sin(0.05),0,cos(0.05))
  #expect(rotated.needsSort(after: original))
}

#if os(Linux)
  @Test(.enabled(if: ProcessInfo.processInfo.environment["SPLAT_SCALE"] == "1"))
  func streamedFiveAndTwentyMillion() throws {
    for count in [5_000_000, 20_000_000] {
      let file = tempCache()
      defer { try? FileManager.default.removeItem(at: file) }
      let start = ContinuousClock.now
      let tree = try SplatTree.build(at: file) { emit in
        for i in 0..<count {
          let p = SIMD3(Float(i % 250), Float(i / 250 % 200), Float(i / 50000))
          try emit(testPoint(p * 0.01))
        }
      }
      let loaded = ContinuousClock.now
      #expect(tree.total == count)
      let full = tree.select(camera(8,x: 1), budget: count)
      #expect(full.count == count)
      let limit = SplatBudget.capacity(available: 512 << 20, maxBuffer: 512 << 20)
      var selected = 0
      let elapsed = ContinuousClock().measure {
        for i in 0..<120 {
          let choice = tree.select(camera(4 + Float(i)/120, x: 1), budget: limit)
          selected += choice.count
          #expect(choice.count <= limit && choice.count > 0)
        }
      }
      print("LOD N=\(count) nodes=\(tree.nodes.count) build=\(start.duration(to: loaded)) full=\(full.count) budget=\(limit) meanDraw=\(selected/120) meanSelect=\(elapsed / 120)")
    }
  }
#endif

@Test func constrainedBudgetSpendsOnTheNearBranchFirst() throws {
  let file = tempCache()
  defer { try? FileManager.default.removeItem(at: file) }
  let tree = try SplatTree.build(at: file, leafSize: 4) { emit in
    for z: Float in [-4,-1] {
      for dz: Float in [-0.05,0.05] {
        for _ in 0..<4 { try emit(testPoint(SIMD3(0,0,z+dz))) }
      }
    }
  }
  let mixed = tree.select(camera(0), budget: 10)
  #expect(mixed.count == 10)
  let near = mixed.ids.filter { tree.nodes[$0].center.z > -2 }
  #expect(near.count == 2 && near.allSatisfy { tree.nodes[$0].children.isEmpty })
  #expect(mixed.ids.contains { !tree.nodes[$0].children.isEmpty })
}

@Test func sortWriterNeverReplacesAReaderOrPublishesFailure() {
  var state = SplatFlights()
  #expect(state.begin(camera(0)) == 0)
  #expect(state.begin(camera(1)) == nil)
  #expect(state.acquire() == nil)
  state.finish(camera(0), success: true)
  #expect(state.acquire() == 0)
  #expect(state.begin(camera(0.001)) == nil)
  #expect(state.begin(camera(1)) == 1)
  #expect(state.acquire() == 0)
  state.finish(camera(1), success: true)
  #expect(state.acquire() == 1)
  state.release(0)
  #expect(state.begin(camera(2)) == nil)
  state.release(0)
  #expect(state.begin(camera(2)) == 0)
  state.finish(camera(2), success: false)
  #expect(state.acquire() == 1)
  #expect(state.begin(camera(2)) == 0)
}
