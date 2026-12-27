import Foundation
import XCTest

@testable import LiveLink

final class DetailTests: XCTestCase {
  func testUnseenPartsShareOneTurnBeforeAnyDetail() throws {
    var schedule = MeshSchedule()
    let a = UUID()
    let b = UUID()
    var state = [a: MeshSchedule.Anchor(count: 1500, version: 1)]
    let first = try XCTUnwrap(schedule.send(anchors: state))
    XCTAssertTrue(first.coarse)
    XCTAssertEqual(first.batches.count, 4)
    state[a] = .init(count: 1500, version: 2)
    state[b] = .init(count: 300, version: 1)
    let second = try XCTUnwrap(schedule.send(anchors: state))
    XCTAssertTrue(second.coarse)
    XCTAssertEqual(second.batches.first?.anchor, b)
    let ids = Set((first.batches + second.batches).map(\.id))
    XCTAssertEqual(ids.count, 6)
    var detailed = Set<UInt32>()
    for _ in ids {
      let full = try XCTUnwrap(schedule.send(anchors: state))
      XCTAssertFalse(full.coarse)
      XCTAssertEqual(full.batches.count, 1)
      let batch = try XCTUnwrap(full.batches.first)
      XCTAssertEqual(batch.kind, .update)
      detailed.insert(batch.id)
    }
    XCTAssertEqual(detailed, ids)
    XCTAssertNil(schedule.send(anchors: state, scanning: false))
    XCTAssertFalse(try XCTUnwrap(schedule.send(anchors: state)).coarse)
  }

  func testMergeWaitsForFullReplacementAndUsesOneTurnPerRemoval() throws {
    var schedule = MeshSchedule()
    let a = UUID()
    let b = UUID()
    let initial = [
      a: MeshSchedule.Anchor(count: 300, version: 1), b: .init(count: 300, version: 1),
    ]
    let first = try XCTUnwrap(schedule.send(anchors: initial))
    let gone = try XCTUnwrap(first.batches.first { $0.anchor == a }?.id)
    for _ in initial { _ = schedule.send(anchors: initial) }
    let merged = [b: MeshSchedule.Anchor(count: 600, version: 2)]
    XCTAssertTrue(try XCTUnwrap(schedule.send(anchors: merged)).coarse)
    for _ in 0..<2 {
      let full = try XCTUnwrap(schedule.send(anchors: merged))
      XCTAssertFalse(full.coarse)
      XCTAssertEqual(full.batches.first?.anchor, b)
      XCTAssertNil(full.remove)
    }
    let removal = try XCTUnwrap(schedule.send(anchors: merged))
    XCTAssertTrue(removal.batches.isEmpty)
    XCTAssertEqual(removal.remove, gone)
  }

  func testInvalidGeometrySkipsThePreview() {
    var p = Packet(.add, ms: 0)
    p.values = [0, 0, 0, 1, 1, 1]
    p.indices = [0, 1, 9]
    XCTAssertTrue(p.coarseMesh().indices.isEmpty)
  }

  func testClusterPreservesWallExtentAndWorstCaseBundleFits() throws {
    var wall = Packet(.add, ms: 1)
    wall.anchor = 32
    for y in 0...10 {
      for x in 0...15 {
        wall.values += [Float(x), Float(y), -1]
        if y < 10 && x < 15 {
          let i = UInt16(16 * y + x)
          wall.indices += [i, i + 1, i + 16, i + 1, i + 17, i + 16]
        }
      }
    }
    let coarse = wall.coarseMesh()
    XCTAssertEqual(coarse.anchor, 32)
    XCTAssertLessThan(coarse.indices.count, wall.indices.count)
    var area: Float = 0
    for i in stride(from: 0, to: coarse.indices.count, by: 3) {
      func p(_ n: Int) -> SIMD2<Float> {
        let j = 3 * Int(coarse.indices[i + n])
        return SIMD2(coarse.values[j], coarse.values[j + 1])
      }
      let u = p(1) - p(0)
      let v = p(2) - p(0)
      area += abs(u.x * v.y - u.y * v.x) / 2
    }
    XCTAssertEqual(area, 150)
    wall.indices = (0..<900).map { UInt16($0) }
    wall.values = (0..<2700).map { Float($0) }
    let sampled = wall.coarseMesh()
    XCTAssertFalse(sampled.indices.isEmpty)
    XCTAssertLessThan(try sampled.encode().count * 4, 15 * 1024)
  }
}
