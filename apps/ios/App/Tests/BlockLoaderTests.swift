import Foundation
import Testing

@testable import AppSupport

@Test func blockLoaderReservesTheWholeReadAndKeepsLevelZeroIfItCannotFit() async throws {
  #expect(BlockLoader.ceiling(available: 100, held: 10) == 44)
  #expect(BlockLoader.ceiling(available: .max, held: .max) == 448 << 20)
  let root = try blockFloor(0)[0]
  #expect(root.pictures.first?.levels == 349_552)
  #expect(root.residentBytes == 2_000 + 349_552 + 65_536)
  #expect(root.readBytes == root.residentBytes + 16 + 2_000 + 2 * 349_552)
  let h = try BlockHarness(depth: 0, ceiling: root.readBytes - 1)
  defer { h.clean() }
  try await h.index()
  let frame = await h.loader.refresh()
  #expect(frame.levelZero == [0])
  #expect(frame.draw.isEmpty && frame.prepare == nil)
  #expect(await h.loader.bytes == 0)
  #expect(h.server.log.count == 1)
  await h.loader.close()
}

@Test func blockLoaderCountsStandingAndCancelledPreparationsUntilActuallyRemoved() async throws {
  let block = try blockFloor(0)[0], cost = block.readBytes
  let h = try BlockHarness(depth: 1, ceiling: cost * 5)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  let log = h.server.log
  #expect(log.map(\.lengths).contains([4, 4, 4, 4]))
  #expect(await h.loader.bytes == cost * 5)
  for id in h.server.pending { h.server.answer(id) }
  await h.loader.finishReads()
  let first = await h.loader.refresh()
  let root = try #require(first.prepare)
  #expect(root.ticket.key.id == 0 && first.draw.isEmpty)
  #expect(await h.loader.refresh().prepare == nil)
  await h.loader.standing(root.ticket)
  #expect(await h.loader.bytes == cost * 4 + block.residentBytes)
  let next = await h.loader.refresh()
  #expect(next.draw == [root.ticket])
  let preparing = try #require(next.prepare)
  let warning = await h.loader.memoryWarning()
  #expect(warning.draw == [root.ticket])
  #expect(warning.remove == [preparing.ticket])
  #expect(await h.loader.bytes == cost + block.residentBytes)
  let smaller = await h.loader.memoryWarning()
  #expect(smaller.remove == [preparing.ticket])
  #expect(await h.loader.bytes == cost + block.residentBytes)
  await h.loader.standing(preparing.ticket)
  await h.loader.removed(preparing.ticket)
  #expect(await h.loader.bytes == block.residentBytes)
  #expect(await h.loader.memoryWarning().draw == [root.ticket])
  let last = await h.loader.memoryWarning()
  #expect(last.remove == [root.ticket])
  #expect(last.levelZero == [0] && last.draw.isEmpty)
  #expect(await h.loader.bytes == block.residentBytes)
  await h.loader.removed(root.ticket)
  #expect(await h.loader.bytes == 0)
  await h.loader.close()
}

@Test func blockLoaderRetriesAndWakesEvenWhenTheCameraNeverMoves() async throws {
  let h = try BlockHarness(depth: 0)
  defer { h.clean() }
  var wakes = h.loader.updates.makeAsyncIterator()
  try await h.index()
  _ = await wakes.next()
  _ = await h.loader.refresh()
  for (i, answer) in [BlockServer.Answer.lost, .short, .whole, .wrong].enumerated() {
    await h.server.arrival(i + 1)
    h.server.answer(i + 1, answer)
    _ = await wakes.next()
    #expect(await h.loader.bytes == 0)
    _ = await h.loader.refresh()
    h.time.advance(2.99)
    _ = await h.loader.refresh()
    #expect(await h.loader.reads.isEmpty)
    h.time.advance(0.02)
    _ = await wakes.next()
    _ = await h.loader.refresh()
  }
  await h.server.arrival(5)
  h.server.answer(5)
  _ = await wakes.next()
  let work = try #require(await h.loader.refresh().prepare)
  #expect(work.data.count == 4)
  await h.loader.close()
}

@Test func blockLoaderStopsAfterThreeIndexFailures() async throws {
  let h = try BlockHarness()
  defer { h.clean() }
  try await h.start()
  for i in 0..<3 {
    await h.server.arrival(i)
    h.server.answer(i, .whole)
    await h.loader.finishReads()
    h.time.advance(3)
    let result = await h.loader.refresh()
    #expect(result.levelZero == [0])
  }
  #expect(await h.loader.reads.isEmpty)
  #expect(h.server.log.count == 3)
  await h.loader.close()
}

@Test func blockLoaderPurgesBadBytesAndGivesUpAfterThreePreparations() async throws {
  let h = try BlockHarness(depth: 0)
  defer { h.clean() }
  try await h.index()
  for i in 1...3 {
    _ = await h.loader.refresh()
    await h.server.arrival(i)
    h.server.answer(i)
    await h.loader.finishReads()
    let work = try #require(await h.loader.refresh().prepare)
    await h.loader.failed(work.ticket)
    let names = try FileManager.default.contentsOfDirectory(atPath: h.folder.appendingPathComponent("blocks").path)
    #expect(!names.contains { $0.hasPrefix("7.0.") })
    h.time.advance(3)
  }
  let frame = await h.loader.refresh()
  #expect(frame.levelZero == [0] && frame.prepare == nil)
  #expect(await h.loader.bytes == 0)
  #expect(h.server.log.count == 4)
  await h.loader.close()
}

@Test func blockLoaderMovingRestAndClose() async throws {
  let h = try BlockHarness(depth: 3)
  defer { h.clean() }
  try await h.index()
  var wakes = h.loader.updates.makeAsyncIterator()
  _ = await wakes.next()
  _ = await h.loader.update([h.input(x: 7)])
  await h.server.waiting(1)
  h.time.advance(0.199)
  _ = await h.loader.refresh()
  #expect(await h.loader.reads.count == 1)
  h.time.advance(0.001)
  _ = await wakes.next()
  _ = await h.loader.refresh()
  await h.server.waiting(4)
  #expect(await h.loader.reads.count == 4)
  _ = await h.loader.update([h.input(x: 8)])
  await h.loader.close()
  #expect(h.server.pending.isEmpty && h.time.waiting == 0)
  #expect(await h.loader.tasks.isEmpty)
  #expect(await h.loader.bytes == 0)
  #expect(await wakes.next() == nil)
}

@Test func blockLoaderIgnoresLateAnswersEvenAfterTheSameBlockIsWantedAgain() async throws {
  let h = try BlockHarness(depth: 1, late: true)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  let group = try #require(h.server.log.firstIndex { $0.lengths.count == 4 })
  let root = try #require(h.server.pending.first { $0 != group })
  h.server.answer(root)
  await h.loader.finishRoot()
  let work = try #require(await h.loader.refresh().prepare)
  await h.loader.standing(work.ticket)
  _ = await h.loader.update([h.input(y: 400)])
  #expect(h.server.cancelled == [group])
  #expect(await h.loader.bytes == h.blocks[0].residentBytes)
  _ = await h.loader.update([h.input()])
  await h.server.waiting(2)
  h.server.answer(group)
  await h.loader.finishCancelled()
  #expect(await h.loader.refresh().prepare == nil)
  #expect(await h.loader.failures.isEmpty)
  h.server.answer(3, .cancelled)
  await h.loader.finishReads()
  #expect(await h.loader.failures.isEmpty)
  #expect(await h.loader.bytes == h.blocks[0].residentBytes)
  await h.loader.close()
}

@Test func blockLoaderGivesUpOnlyTheFailedGroupAndRemembersTheVersion() async throws {
  let h = try BlockHarness(depth: 1)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  for id in h.server.pending { h.server.answer(id) }
  await h.loader.finishReads()
  let root = try #require(await h.loader.refresh().prepare)
  await h.loader.standing(root.ticket)
  var failures = 0
  for _ in 0..<6 {
    let frame = await h.loader.refresh()
    #expect(frame.draw == [root.ticket])
    let work = try #require(frame.prepare)
    if work.ticket.key.id != 1 {
      await h.loader.standing(work.ticket)
    } else {
      failures += 1
      await h.loader.failed(work.ticket)
      if failures == 3 { break }
      h.time.advance(3)
      let next = await h.loader.refresh()
      if let other = next.prepare { await h.loader.standing(other.ticket) }
      await h.server.waiting(1)
      let id = try #require(h.server.pending.first)
      #expect(h.server.log[id].lengths == [4])
      h.server.answer(id)
      await h.loader.finishReads()
    }
  }
  #expect(failures == 3)
  h.time.advance(30)
  let frame = await h.loader.refresh()
  #expect(frame.prepare == nil && frame.draw == [root.ticket])
  #expect(await h.loader.reads.isEmpty)
  let replaced = await h.loader.update([nil, h.input()])
  for ticket in replaced.remove { await h.loader.removed(ticket) }
  await h.loader.finishOpening()
  _ = await h.loader.refresh()
  await h.loader.finishReads()
  _ = await h.loader.refresh()
  await h.loader.finishReads()
  let current = try #require(await h.loader.refresh().prepare)
  await h.loader.standing(root.ticket)
  #expect(await h.loader.refresh().draw.isEmpty)
  await h.loader.standing(current.ticket)
  #expect(await h.loader.refresh().draw == [current.ticket])
  #expect(h.server.log.count == 5)
  await h.loader.close()
}

@Test func blockLoaderEvictsTheOldestLeafBeforeItsParent() async throws {
  let h = try BlockHarness()
  defer { h.clean() }
  try await h.index()
  let loader = h.loader
  // Looking into the far corner keeps the last four leaves more recent than the rest.
  let keys = h.blocks.indices.map { BlockLoader.Key(model: 0, version: 7, id: $0) }
  let cost = h.blocks[0].residentBytes
  for _ in 0...3 {
    let frame = await loader.refresh()
    if let work = frame.prepare { await loader.standing(work.ticket) }
    await loader.settle(h.server)
    for id in h.server.pending { h.server.answer(id) }
    await loader.finishReads()
  }
  while let work = await loader.refresh().prepare { await loader.standing(work.ticket) }
  #expect(await loader.bytes == cost * keys.count)
  _ = await loader.update([h.input(x: 15, z: 15)])
  await loader.reconcile(.init(want: [keys[0]], spare: (keys.count - 2) * cost))
  let removed = await loader.entries.compactMap { key, entry -> Int? in
    if case .dropping = entry.state { return key.id }
    return nil
  }
  #expect(removed == [16])
  await loader.close()
}

@Test func blockLoaderDropsEarlyChildrenWhenTheRootNoLongerFits() async throws {
  let h = try BlockHarness(depth: 1, ceiling: 16 << 20, rootGPU: 3_000_000)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  let siblings = try #require(h.server.log.firstIndex { $0.lengths.count == 4 })
  h.server.answer(siblings)
  await h.loader.settle(h.server)
  let child = try #require(await h.loader.refresh().prepare)
  await h.loader.standing(child.ticket)
  let frame = await h.loader.memoryWarning()
  #expect(frame.draw.isEmpty && frame.levelZero == [0])
  #expect(frame.remove == [child.ticket])
  await h.loader.removed(child.ticket)
  #expect(await h.loader.bytes == 0)
  await h.loader.close()
}
