import Foundation

/// Keep the view identity and any memory warnings across scene replacements.
@MainActor final class BlockSession {
  let focus: Int
  private(set) var ceiling: Int
  var closing: Task<Void, Never>?
  private let retiring = DispatchGroup()

  init(focus: Int, available: Int) {
    self.focus = focus
    ceiling = BlockLoader.ceiling(available: available, held: 0)
  }

  func warning() { ceiling /= 2 }

  func retire(_ loader: BlockLoader, _ ticket: BlockLoader.Ticket) -> BlockRetirement {
    BlockRetirement(loader, ticket, retiring)
  }

  func afterRelease(_ open: @escaping @MainActor @Sendable () -> Void) {
    retiring.notify(queue: .main) { open() }
  }
}

/// The transaction and the detached node both own this receipt. A replacement
/// scene waits for the same releases as the current loader.
final class BlockRetirement: Sendable {
  private let loader: BlockLoader
  private let ticket: BlockLoader.Ticket
  private let group: DispatchGroup

  fileprivate init(_ loader: BlockLoader, _ ticket: BlockLoader.Ticket, _ group: DispatchGroup) {
    self.loader = loader
    self.ticket = ticket
    self.group = group
    group.enter()
  }

  deinit {
    Task { [loader, ticket, group] in
      await loader.removed(ticket)
      group.leave()
    }
  }
}

/// Coalesce camera changes and loader news, including changes while choosing.
/// Backgrounding and memory pressure interrupt the wait for the next frame.
@MainActor final class BlockPlayback {
  typealias Inputs = [BlockLoader.Input?]
  private let loader: BlockLoader
  private let clock: BlockLoader.Clock
  private let camera: () -> Inputs?
  private let display: (BlockLoader.Frame) -> Void
  private var news: Task<Void, Never>?
  private var runner: Task<Void, Never>?
  private var sleep: Task<Void, Never>?
  private var next = 0.0
  private var dirty = false
  private var warnings = 0
  private var background = false
  private var stopping = false

  init(loader: BlockLoader, clock: BlockLoader.Clock = .init(), camera: @escaping () -> Inputs?,
    display: @escaping (BlockLoader.Frame) -> Void) {
    self.loader = loader
    self.clock = clock
    self.camera = camera
    self.display = display
    news = Task { [weak self] in
      for await _ in loader.updates { self?.changed() }
    }
  }

  func changed() {
    guard !background else { return }
    dirty = true
    start()
  }

  func warning() {
    warnings += 1
    start()
  }

  func setBackground(_ value: Bool) {
    guard background != value else { return }
    background = value
    if value { stopping = true }
    dirty = !value
    start()
  }

  private func start() {
    guard news != nil else { return }
    if stopping || warnings > 0 { sleep?.cancel() }
    if runner == nil { runner = Task { await run() } }
  }

  private func run() async {
    defer { runner = nil }
    while !Task.isCancelled {
      let frame: BlockLoader.Frame
      if stopping || warnings > 0 {
        let stop = stopping || background, count = warnings
        stopping = false
        warnings = 0
        if stop { frame = await loader.suspend(warnings: count) }
        else { frame = await loader.memoryWarning(count) }
      } else {
        guard dirty, !background else { return }
        if next > clock.now() {
          let wait = Task { [clock, next] in
            do { try await clock.sleepUntil(next) } catch {}
          }
          sleep = wait
          await wait.value
          sleep = nil
          continue
        }
        dirty = false
        guard let inputs = camera() else { return }
        next = clock.now() + 0.1
        frame = await loader.update(inputs)
      }
      if !Task.isCancelled {
        if stopping, let work = frame.prepare { await loader.returnWork(work) }
        else if !stopping { display(frame) }
      }
    }
  }

  func close() {
    news?.cancel()
    news = nil
    sleep?.cancel()
    runner?.cancel()
  }
}

extension TexturedWalls.Faces {
  @MainActor func prepareBoth(_ prepare: (Self) async -> Bool) async -> Bool {
    for mode in [self == .cullBack ? Self.doubleSided : .cullBack, self] {
      guard !Task.isCancelled, await prepare(mode) else { return false }
    }
    return !Task.isCancelled
  }
}
