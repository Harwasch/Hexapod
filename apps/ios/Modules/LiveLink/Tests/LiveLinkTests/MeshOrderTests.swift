import XCTest

@testable import LiveLink

/// Diagnosis 3b: the web must never see a hole between a remove and its replacement.
final class MeshOrderTests: XCTestCase {
  private func anchors(_ values: [UUID: (Int, Int)]) -> [UUID: MeshSchedule.Anchor] {
    values.mapValues { MeshSchedule.Anchor(count: $0.0, version: $0.1) }
  }

  func testChangedBatchesGoBeforeTheRoundRobin() throws {
    var schedule = MeshSchedule()
    let ids = (0..<5).map { _ in UUID() }
    var state = Dictionary(uniqueKeysWithValues: ids.map { ($0, (300, 0)) })
    for _ in ids { _ = schedule.next(anchors: anchors(state)) }
    // Everything was sent once. One anchor changes shape without changing its count.
    state[ids[3]] = (300, 1)
    let batch = try XCTUnwrap(schedule.next(anchors: anchors(state)).batch)
    XCTAssertEqual(batch.anchor, ids[3])
    XCTAssertEqual(batch.kind, .update)
    // A new anchor also goes first.
    let fresh = UUID()
    state[fresh] = (450, 0)
    XCTAssertEqual(schedule.next(anchors: anchors(state)).batch?.anchor, fresh)
    XCTAssertEqual(schedule.next(anchors: anchors(state)).batch?.anchor, fresh)
    XCTAssertEqual(schedule.pendingCount, 0)
  }

  func testRemoveTravelsWithItsReplacementNeverBefore() throws {
    var schedule = MeshSchedule()
    let a = UUID(), b = UUID()
    var state = [a: (300, 0), b: (300, 0)]
    for _ in 0..<2 { _ = schedule.next(anchors: anchors(state)) }
    // ARKit merges a into b: a vanishes, b grows to two batches.
    state = [b: (600, 1)]
    let first = schedule.next(anchors: anchors(state))
    XCTAssertTrue(first.removed.isEmpty, "remove sent before the replacement drew")
    XCTAssertEqual(first.batch?.anchor, b)
    let second = schedule.next(anchors: anchors(state))
    XCTAssertEqual(second.batch?.anchor, b)
    XCTAssertEqual(second.removed.count, 1, "remove goes out with the last replacement batch")
    XCTAssertEqual(schedule.heldRemoves, 0)
  }

  func testHeldRemovesAreBoundedUnderContinuousChange() throws {
    var schedule = MeshSchedule()
    let a = UUID(), b = UUID(), c = UUID()
    var state = [a: (300, 0), b: (300, 0), c: (300, 0)]
    for _ in 0..<3 { _ = schedule.next(anchors: anchors(state)) }
    state = [b: (300, 1), c: (300, 1)]
    var released = 0
    var calls = 0
    // b keeps changing every frame. The remove waits only for what was pending when it arose.
    for version in 2..<20 where released == 0 {
      state[b] = (300, version)
      released += schedule.next(anchors: anchors(state)).removed.count
      calls += 1
    }
    XCTAssertEqual(released, 1)
    XCTAssertLessThanOrEqual(calls, 2)
  }

  func testUnchangedGeometryStillReplaysWhileScanning() throws {
    var schedule = MeshSchedule()
    let quiet = UUID(), busy = UUID()
    var state = [quiet: (300, 0), busy: (300, 0)]
    for _ in 0..<2 { _ = schedule.next(anchors: anchors(state)) }
    var replays = 0
    for version in 1...(3 * MeshSchedule.replayEvery) {
      state[busy] = (300, version)
      if schedule.next(anchors: anchors(state)).batch?.anchor == quiet { replays += 1 }
    }
    // A viewer that joins mid-scan still receives the quiet anchor.
    XCTAssertGreaterThanOrEqual(replays, 2)
  }

  func testLongScanKeepsPerFrameWorkBounded() {
    // 600 anchors arriving over time, a few changing per frame: pending never grows past
    // the live batches and holds never accumulate.
    var schedule = MeshSchedule()
    var state: [UUID: (Int, Int)] = [:]
    var ids: [UUID] = []
    for frame in 0..<1200 {
      if frame % 2 == 0 {
        let id = UUID()
        ids.append(id)
        state[id] = (600, 0)
      }
      for k in 0..<3 {
        let id = ids[(frame * 7 + k * 13) % ids.count]
        state[id] = (state[id]!.0, frame)
      }
      if frame % 50 == 49, ids.count > 4 {
        let gone = ids.removeFirst()
        state[gone] = nil
      }
      _ = schedule.next(anchors: anchors(state))
      XCTAssertLessThanOrEqual(schedule.pendingCount, ids.count * 2)
      XCTAssertLessThan(schedule.heldRemoves, 40)
    }
  }
}
