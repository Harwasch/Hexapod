import Foundation

actor BlockLoader {
  struct Clock: Sendable {
    var now: @Sendable () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }
    var sleepUntil: @Sendable (TimeInterval) async throws -> Void = { deadline in
      try await Task.sleep(for: .seconds(max(0, deadline - ProcessInfo.processInfo.systemUptime)))
    }
  }

  struct Input: Equatable, Sendable {
    let version: Int
    let view: BlockChoice.View
  }

  struct Key: Hashable, Sendable {
    let model, version, id: Int
  }

  struct Ticket: Hashable, Sendable {
    let key: Key
    let serial = UUID()
  }

  struct Work: Sendable {
    let ticket: Ticket
    let block: Block
    let data: Data
  }

  struct Frame: Sendable {
    let prepare: Work?
    let draw: [Ticket]
    let levelZero: [Int]
    let remove: [Ticket]
  }

  static func ceiling(available: Int, held: Int) -> Int {
    let limit = 448 << 20
    let cap = limit * 5 / 2
    return min(limit, (min(cap, max(0, available)) + min(cap, max(0, held))) * 2 / 5)
  }

  enum State {
    case reading(UUID), ready(Data), preparing, standing, dropping
  }

  struct Entry {
    let ticket: Ticket
    var state: State
    var bytes: Int
    var used: Int
  }

  struct Failure {
    var count = 0
    var retry: TimeInterval = 0
  }

  let feed: PlaceFeed
  let store: PlaceModelStore
  let clock: Clock
  let fetch: BlockRange.Fetch
  let target: Double
  nonisolated let updates: AsyncStream<Void>
  let wake: AsyncStream<Void>.Continuation

  var inputs = [Input?]()
  let visit = UUID()
  var selection: UUID?
  var opening: Bool { selection != nil }
  var indexes = [Int: [Block]]()
  var lengths = [Int: Int]()
  var failures = [BlockStore.Key: Failure]()
  var purging = Set<BlockStore.Key>()
  var entries = [Key: Entry]()
  var tasks = [UUID: Task<Void, Never>]()
  var alarm: (id: UUID, deadline: TimeInterval)?
  var rest: TimeInterval = 0
  private var preparing: Ticket?
  private var displayed = [Key]()
  var tick = 0
  var closed = false
  private(set) var ceiling: Int

  var bytes: Int { entries.values.reduce(0) { $0 + $1.bytes } }
  var reads: Set<UUID> {
    Set(entries.values.compactMap { if case .reading(let id) = $0.state { return id }; return nil })
  }

  init(feed: PlaceFeed, store: PlaceModelStore, ceiling: Int, target: Double = 2,
    clock: Clock = Clock(), fetch: @escaping BlockRange.Fetch = BlockRange.download) {
    self.feed = feed
    self.store = store
    self.ceiling = max(0, min(448 << 20, ceiling))
    self.target = target
    self.clock = clock
    self.fetch = fetch
    (updates, wake) = AsyncStream.makeStream(bufferingPolicy: .bufferingNewest(1))
  }

  /// Inputs follow the level 0 scene's part order. A nil slot stays at level 0.
  func update(_ next: [Input?]) -> Frame {
    guard !closed else { return empty }
    if !inputs.isEmpty, inputs != next { rest = clock.now() + 0.2 }
    if inputs.map({ $0?.version }) != next.map({ $0?.version }) {
      for model in inputs.indices where !next.indices.contains(model) || next[model]?.version != inputs[model]?.version {
        indexes[model] = nil
        lengths[model] = nil
      }
      inputs = next
      open()
    } else { inputs = next }
    return refresh()
  }

  func memoryWarning(_ count: Int = 1) -> Frame {
    ceiling >>= count
    return refresh()
  }

  // A quick app switch keeps even the spare nodes. Under pressure choose
  // only among standing blocks, without reserving space for future reads.
  func suspend(warnings: Int = 0) -> Frame {
    ceiling >>= warnings
    timer(.infinity)
    rest = 0
    var plan = Plan(draw: displayed, spare: ceiling)
    for (key, entry) in entries {
      if case .standing = entry.state {
        plan.want.append(key)
        plan.spare -= entry.bytes
      }
    }
    if plan.spare < 0 { plan = choice(clock.now(), standingOnly: true) }
    reconcile(plan)
    return frame(plan, work: nil)
  }

  /// One handoff per frame. Showing the final sibling reveals its entire group atomically.
  func refresh() -> Frame {
    guard !closed else { return empty }
    tick += 1
    let now = clock.now()
    let plan = choice(now)
    reconcile(plan)
    schedule(plan, now: now)
    var work: Work?
    if preparing == nil {
      for key in plan.want {
        guard let entry = entries[key], case .ready(let data) = entry.state,
          let block = indexes[key.model]?[key.id] else { continue }
        entries[key]?.state = .preparing
        preparing = entry.ticket
        work = Work(ticket: entry.ticket, block: block, data: data)
        break
      }
    }
    return frame(plan, work: work)
  }

  private func frame(_ plan: Plan, work: Work?) -> Frame {
    displayed = plan.draw
    let draw = displayed.compactMap { entries[$0]?.ticket }
    let visible = Set(draw.map { $0.key.model })
    let remove = entries.values.compactMap { entry -> Ticket? in
      if case .dropping = entry.state { return entry.ticket }
      return nil
    }
    return Frame(prepare: work, draw: draw, levelZero: inputs.indices.filter { !visible.contains($0) }, remove: remove)
  }

  private var empty: Frame { Frame(prepare: nil, draw: [], levelZero: Array(inputs.indices), remove: []) }

  func returnWork(_ work: Work) {
    guard preparing == work.ticket else { return }
    entries[work.ticket.key]?.state = .ready(work.data)
    preparing = nil
  }

  /// The scene has released the encoded bytes and finished preparing the node.
  func standing(_ ticket: Ticket) {
    let key = ticket.key
    guard let entry = entries[key], entry.ticket == ticket, case .preparing = entry.state,
      let block = indexes[key.model]?[key.id] else { return }
    preparing = nil
    entries[key]?.state = .standing
    entries[key]?.bytes = block.residentBytes
    failures[file(key)] = nil
    wake.yield()
  }

  /// A failed preparation owns no node or bytes by the time it reports back.
  func failed(_ ticket: Ticket) async {
    let key = ticket.key
    if preparing == ticket, case .dropping = entries[key]?.state {
      removed(ticket)
      return
    }
    guard let entry = entries[key], entry.ticket == ticket, case .preparing = entry.state else { return }
    entries[key] = nil
    preparing = nil
    let bad = file(key)
    purging.insert(bad)
    fail(key, permanentAfterThree: true)
    await store.badBlock(bad)
    guard !closed else { return }
    purging.remove(bad)
    wake.yield()
  }

  /// Includes cancelled preparations. Merely asking the scene to drop a node frees nothing.
  func removed(_ ticket: Ticket) {
    guard let entry = entries[ticket.key], entry.ticket == ticket, case .dropping = entry.state else { return }
    if preparing == ticket { preparing = nil }
    entries[ticket.key] = nil
    wake.yield()
  }

  func file(_ key: Key) -> BlockStore.Key {
    .init(scene: feed.scene, version: key.version, id: key.id)
  }

  func fail(_ key: Key, permanentAfterThree: Bool) {
    var failure = failures[file(key)] ?? Failure()
    if permanentAfterThree { failure.count += 1 }
    failure.retry = clock.now() + 3
    failures[file(key)] = failure
    if failure.count == 3, key.id >= 0 { giveUp(key.model, id: key.id) }
  }

  func giveUp(_ model: Int, id: Int) {
    // No sibling can replace its parent alone. Keep the entire group coarse.
    guard indexes[model]?.indices.contains(id) == true, let parent = indexes[model]?[id].parent else { return }
    if parent < 0 { indexes[model] = [] }
    else { indexes[model]?[parent].children = [] }
  }

  /// Call once the scene has stopped preparing and released all its nodes.
  func close() async {
    closed = true
    wake.finish()
    let running = Array(tasks.values)
    for task in running { task.cancel() }
    entries.removeAll()
    displayed.removeAll()
    preparing = nil
    indexes.removeAll()
    alarm = nil
    for task in running { await task.value }
    await store.closeBlocks(feed.scene, visit: visit)
  }
}
