import Foundation
import Synchronization
import Testing

@testable import AppSupport

final class BlockTime: Sendable {
  private struct State {
    var now = 0.0
    var waits = [UUID: (TimeInterval, CheckedContinuation<Void, any Error>)]()
  }
  private let state = Mutex(State())
  var waiting: Int { state.withLock { $0.waits.count } }
  var clock: BlockLoader.Clock {
    .init(now: { self.state.withLock { $0.now } }, sleepUntil: { try await self.wait($0) })
  }

  func advance(_ value: Double) {
    state.withLock { state in
      state.now += value
      for (id, wait) in state.waits where wait.0 <= state.now {
        state.waits.removeValue(forKey: id)?.1.resume()
      }
    }
  }

  private func wait(_ deadline: Double) async throws {
    let id = UUID()
    try await withTaskCancellationHandler {
      try await withCheckedThrowingContinuation { (reply: CheckedContinuation<Void, any Error>) in
        state.withLock {
          if Task.isCancelled { reply.resume(throwing: CancellationError()) }
          else if deadline <= $0.now { reply.resume() }
          else { $0.waits[id] = (deadline, reply) }
        }
      }
    } onCancel: {
      self.state.withLock { $0.waits.removeValue(forKey: id)?.1.resume(throwing: CancellationError()) }
    }
  }
}

final class BlockServer: Sendable {
  enum Answer { case ok, lost, short, whole, wrong, cancelled }
  private struct State {
    var log = [BlockRange]()
    var pending = [Int: CheckedContinuation<Answer, Never>]()
    var cancelled = Set<Int>()
  }
  private let state = Mutex(State())
  let file: Data
  let late: Bool
  private let arrivals = AsyncStream<Void>.makeStream(bufferingPolicy: .bufferingNewest(1))
  var log: [BlockRange] { state.withLock { $0.log } }
  var pending: [Int] { state.withLock { $0.pending.keys.sorted() } }
  var cancelled: Set<Int> { state.withLock { $0.cancelled } }

  init(_ index: Data, late: Bool) throws {
    let blocks = try BlockPack.readIndex(index)
    file = index + Data(blocks.flatMap { Array(repeating: UInt8(truncatingIfNeeded: $0.id), count: $0.length) })
    self.late = late
  }

  func fetch(_ range: BlockRange) async throws -> BlockRange.Reply {
    let id = state.withLock { $0.log.append(range); return $0.log.count - 1 }
    let answer: Answer = await withTaskCancellationHandler {
      await withCheckedContinuation { reply in
        state.withLock {
          if Task.isCancelled && !late { reply.resume(returning: .cancelled) }
          else { $0.pending[id] = reply }
        }
        arrivals.continuation.yield()
      }
    } onCancel: {
      self.state.withLock {
        $0.cancelled.insert(id)
        if !self.late { $0.pending.removeValue(forKey: id)?.resume(returning: .cancelled) }
      }
    }
    if answer == .lost { throw URLError(.timedOut) }
    if answer == .cancelled { throw CancellationError() }
    var at = range.start
    var parts = range.lengths.map { length -> Data in
      defer { at += length }
      return Data(file.dropFirst(at).prefix(length))
    }
    let end = min(file.count, at)
    if answer == .short { parts[0] = parts[0].dropLast() }
    return .init(status: answer == .whole ? 200 : 206,
      contentRange: "bytes \(answer == .wrong ? 1 : range.start)-\(end - 1)/\(file.count)", parts: parts)
  }

  func answer(_ id: Int, _ answer: Answer = .ok) {
    state.withLock { $0.pending.removeValue(forKey: id)?.resume(returning: answer) }
  }

  func waiting(_ count: Int) async {
    var events = arrivals.stream.makeAsyncIterator()
    while pending.count < count, await events.next() != nil {}
    #expect(pending.count == count)
  }

  func arrival(_ id: Int) async {
    await waiting(1)
    #expect(pending == [id])
  }
}

struct BlockHarness {
  let cache: URL
  let feed: PlaceFeed
  let store: PlaceModelStore
  let server: BlockServer
  let time = BlockTime()
  let loader: BlockLoader
  let blocks: [Block]
  var folder: URL { cache.appendingPathComponent("\(PlaceModelStore.folder)/\(feed.scene)") }

  init(depth: Int = 2, ceiling: Int = 32 << 20, late: Bool = false, rootGPU: Double? = nil) throws {
    cache = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let configuration = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"), writeToken: UUID().uuidString)
    feed = try #require(PlaceFeed(place: .scene(UUID()), configuration: configuration))
    store = PlaceModelStore(cache: cache)
    let index = floorIndex(depth, rootGPU: rootGPU)
    blocks = try BlockPack.readIndex(index)
    server = try BlockServer(index, late: late)
    loader = BlockLoader(feed: feed, store: store, ceiling: ceiling, clock: time.clock, fetch: server.fetch)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  func clean() { try? FileManager.default.removeItem(at: cache) }

  func input(_ version: Int = 7, x: Double = 8, y: Double = 1, z: Double = 8) -> BlockLoader.Input {
    .init(version: version, view: .init(eye: SIMD3(x, y, z), planes: [], pixels: 1000))
  }

  func start(_ views: [BlockLoader.Input?]? = nil) async throws {
    _ = await loader.update(views ?? [input()])
    await loader.finishOpening()
    _ = await loader.refresh()
  }

  func index() async throws {
    try await start()
    await server.arrival(0)
    server.answer(0)
    await loader.finishReads()
  }
}

extension BlockLoader {
  func finishOpening() async {
    if let selection { await tasks[selection]?.value }
  }

  func finishReads() async {
    for id in reads { await tasks[id]?.value }
  }

  func finishRoot() async {
    if case .reading(let id) = entries[key(0, 0)]?.state { await tasks[id]?.value }
  }

  func finishCancelled() async {
    for task in tasks.values where task.isCancelled { await task.value }
  }

  func settle(_ server: BlockServer) async {
    await finishCancelled()
    // Each remaining job either completes from disk or arrives at the fake server.
    while reads.count != server.pending.count { await Task.yield() }
  }
}
