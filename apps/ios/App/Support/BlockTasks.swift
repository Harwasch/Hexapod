import Foundation

extension BlockLoader {
  func open() {
    if let selection { tasks[selection]?.cancel() }
    let id = UUID()
    selection = id
    let versions = Set(inputs.compactMap { $0?.version })
    tasks[id] = Task {
      await store.openBlocks(feed.scene, versions: versions, visit: visit)
      tasks[id] = nil
      guard !closed, selection == id else { return }
      selection = nil
      wake.yield()
    }
  }

  func start(_ item: Key, blocks: [Block], length: Int) {
    let id = UUID()
    let keys = blocks.isEmpty ? [item] : blocks.map { key(item.model, $0.id) }
    for (i, key) in keys.enumerated() {
      entries[key] = Entry(ticket: Ticket(key: key), state: .reading(id),
        bytes: blocks.isEmpty ? length : blocks[i].readBytes, used: tick)
    }
    let read = BlockRead(feed: feed, visit: visit, version: item.version, fetch: fetch)
    tasks[id] = Task {
      let results: [BlockRead.Result]
      do {
        if blocks.isEmpty { results = [try await read.index(length, in: store)] }
        else { results = try await read.bodies(blocks, in: store) }
      } catch {
        let cancelled = error is CancellationError || (error as? URLError)?.code == .cancelled
        results = Array(repeating: cancelled ? .cancelled : .failed, count: keys.count)
      }
      tasks[id] = nil
      guard !closed, !Task.isCancelled else { return }
      for (key, result) in zip(keys, results) {
        guard case .reading(let current) = entries[key]?.state, current == id else { continue }
        switch result {
        case .bytes(let data):
          entries[key]?.state = .ready(data)
        case .index(let blocks):
          entries[key] = nil
          indexes[key.model] = blocks
          failures[file(key)] = nil
          for (bad, failure) in failures where bad.version == key.version && failure.count == 3 {
            giveUp(key.model, id: bad.id)
          }
        case .longer(let length):
          entries[key] = nil
          lengths[key.model] = length
        case .failed:
          entries[key] = nil
          if key.id < 0 { lengths[key.model] = nil }
          fail(key, permanentAfterThree: key.id < 0)
        case .cancelled:
          entries[key] = nil
        }
      }
      wake.yield()
    }
  }

  func timer(_ deadline: TimeInterval) {
    if alarm?.deadline == deadline { return }
    if let alarm { tasks[alarm.id]?.cancel() }
    alarm = nil
    guard deadline.isFinite else { return }
    let id = UUID()
    alarm = (id, deadline)
    tasks[id] = Task {
      defer { tasks[id] = nil }
      do { try await clock.sleepUntil(deadline) } catch { return }
      guard !closed, alarm?.id == id else { return }
      alarm = nil
      wake.yield()
    }
  }
}
