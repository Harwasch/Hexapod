import Foundation
import Testing

@testable import AppSupport

extension BlockLoader {
  func checkBudget(_ blocks: [Block]) {
    var held = 0, leaving = 0, cancellable = 0
    for (key, entry) in entries {
      let count: Int
      switch entry.state {
      case .standing: count = blocks[key.id].residentBytes
      case .dropping:
        #expect(entry.bytes == blocks[key.id].residentBytes || entry.bytes == blocks[key.id].readBytes)
        count = entry.bytes
        leaving += count
      case .reading, .ready, .preparing:
        count = key.id < 0 ? (lengths[key.model] ?? BlockPack.first) : blocks[key.id].readBytes
        cancellable += count
      }
      #expect(count == entry.bytes)
      held += count
    }
    #expect(bytes == held)
    #expect(held - leaving <= ceiling)
    if held > ceiling { #expect(cancellable == 0) }
  }

  func checkCoverage(_ frame: Frame, blocks: [Block]) {
    let shown = Set(frame.draw)
    #expect(shown.count == frame.draw.count)
    #expect(shown.isDisjoint(with: frame.remove))
    for ticket in shown {
      guard let entry = entries[ticket.key], entry.ticket == ticket, case .standing = entry.state
      else { Issue.record("Tried to show an unprepared node"); return }
    }
    for model in inputs.indices {
      let ids = Set(frame.draw.filter { $0.key.model == model }.map { $0.key.id })
      var stack = [0]
      var covered = Set<Int>()
      while let id = stack.popLast() {
        if ids.contains(id) { covered.insert(id) }
        else if id == 0 && frame.levelZero.contains(model) { continue }
        else if blocks[id].children.isEmpty { Issue.record("Missing part of scan"); return }
        else { stack.append(contentsOf: blocks[id].children) }
      }
      #expect(covered == ids)
      #expect(frame.levelZero.contains(model) == ids.isEmpty)
    }
  }
}

@Test func blockLoaderSeededCameraPathKeepsTheCeilingAndCoverage() async throws {
  let h = try BlockHarness(depth: 3, ceiling: 56 << 20)
  defer { h.clean() }
  var seed = 11
  func next(_ n: Int) -> Int {
    seed = seed * 16807 % 2147483647
    return seed % n
  }
  var preparing: BlockLoader.Ticket?
  var removed = [BlockLoader.Ticket]()
  let loader = h.loader
  var views = [h.input(7), h.input(8)]
  try await h.start(views)
  var failures = Set<Int>(), warnings = 0, most = 0
  for step in 0..<240 {
    await loader.settle(h.server)
    await loader.checkBudget(h.blocks)
    let log = h.server.log
    let requests = h.server.pending.sorted {
      let a = log[$0], b = log[$1]
      if a.start != b.start { return a.start < b.start }
      return a.request.url!.path < b.request.url!.path
    }
    for id in requests where next(4) != 0 {
      let kind = next(12)
      if log[id].start > 0, kind < 3 {
        h.server.answer(id, [BlockServer.Answer.lost, .short, .whole][kind])
        failures.insert(kind)
      } else { h.server.answer(id) }
    }
    await loader.settle(h.server)
    await loader.checkBudget(h.blocks)
    if let ticket = preparing, next(4) != 0 {
      await loader.standing(ticket)
      preparing = nil
      await loader.checkBudget(h.blocks)
    }
    if !removed.isEmpty, next(3) != 0 {
      await loader.removed(removed.remove(at: next(removed.count)))
      await loader.checkBudget(h.blocks)
    }
    h.time.advance(Double(next(6)) / 10)
    if step % 7 == 0 {
      views = [7, 8].map { h.input($0, x: Double(next(16)), y: 0.3 + Double(next(3)), z: Double(next(16))) }
    }
    let frame: BlockLoader.Frame
    if step > 45, next(25) == 0 {
      frame = await loader.memoryWarning()
      warnings += 1
    } else { frame = await loader.update(views) }
    await loader.checkBudget(h.blocks)
    await loader.checkCoverage(frame, blocks: h.blocks)
    most = max(most, frame.draw.count)
    for ticket in frame.remove where !removed.contains(ticket) {
      if ticket == preparing { preparing = nil }
      removed.append(ticket)
    }
    if let work = frame.prepare {
      #expect(preparing == nil)
      #expect(work.data == Data(repeating: UInt8(work.ticket.key.id), count: 4))
      preparing = work.ticket
    }
  }
  #expect(warnings >= 3)
  #expect(failures == [0, 1, 2])
  #expect(most > 2)
  await loader.close()
}

@Test func blockLoaderSharedReadKeepsEveryRemainingWaiter() async throws {
  let h = try BlockHarness(depth: 1)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  let group = try #require(h.server.log.firstIndex { $0.lengths.count == 4 })
  // Ordinary camera choices want siblings together. Exercise cancellation one waiter at a time.
  let keys = (0...4).map { BlockLoader.Key(model: 0, version: 7, id: $0) }
  for n in (1...3).reversed() {
    await h.loader.reconcile(.init(want: Array(keys.prefix(n + 1)), spare: 0))
    #expect(!h.server.cancelled.contains(group))
    #expect(await h.loader.reads.count == 2)
  }
  await h.loader.reconcile(.init(want: [keys[0]], spare: 0))
  #expect(h.server.cancelled == [group])
  #expect(await h.loader.reads.count == 1)
  await h.loader.close()
}
