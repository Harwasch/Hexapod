import CPhoneTime
import Foundation

func quit(_ message: String) -> Never {
  FileHandle.standardError.write(Data("PhoneFlight: \(message)\n".utf8))
  exit(1)
}

/// The one clock of a flight. All Swift jobs run on this thread, first come first served. Only when
/// none is left does time move on, to the next wait that ends. So the app's tasks and actors stay as
/// they are, take no time by themselves, and run in the same order every time.
final class VirtualTime: @unchecked Sendable {
  static let shared = VirtualTime()

  /// Who goes first when several waits end together. A press comes after the guard's tick, so it
  /// belongs to that tick's line in the log.
  enum Turn: Int { case world, radio, app, guardian, person }

  private struct Waiting {
    let at: Int
    let turn: Turn
    let id: Int
    let wake: CheckedContinuation<Void, any Error>
    func before(_ other: Self) -> Bool {
      (at, turn.rawValue, id) < (other.at, other.turn.rawValue, other.id)
    }
  }
  private var micros = 0
  private var jobs = [UnsafeMutableRawPointer]()
  private var next = 0
  private var waiting = [Waiting]()
  private var count = 0
  /// The aircraft adds up its own steps. A report is never from the future by a rounding error.
  var aircraft = 0.0
  var now: Double { max(Double(micros) / 1e6, aircraft) }

  func take() {
    phone_time_take(
      { job in VirtualTime.shared.add(job) }, { quit("A real sleep in a simulated flight") })
  }

  private func add(_ job: UnsafeMutableRawPointer) {
    precondition(Thread.isMainThread, "A job from another thread")
    jobs.append(job)
  }

  func pause(_ length: Duration, _ turn: Turn = .app) async throws {
    let (seconds, atto) = length.components
    try await pause(micros: Int(seconds) * 1_000_000 + Int(atto / 1_000_000_000_000), turn)
  }

  private func pause(micros length: Int, _ turn: Turn) async throws {
    count += 1
    let id = count
    let at = micros + max(0, length)
    try await withTaskCancellationHandler {
      try await withCheckedThrowingContinuation { (wake: CheckedContinuation<Void, any Error>) in
        if Task.isCancelled { return wake.resume(throwing: CancellationError()) }
        let item = Waiting(at: at, turn: turn, id: id, wake: wake)
        waiting.insert(item, at: waiting.firstIndex(where: item.before) ?? waiting.endIndex)
      }
    } onCancel: {
      guard let i = waiting.firstIndex(where: { $0.id == id }) else { return }
      waiting.remove(at: i).wake.resume(throwing: CancellationError())
    }
  }

  func run(until done: () -> Bool) {
    var busy = 0
    while !done() {
      if next < jobs.count {
        let job = jobs[next]
        next += 1
        busy += 1
        if busy > 5_000_000 { quit("Time stands still at \(now) s") }
        phone_time_run(job)
      } else {
        jobs.removeAll(keepingCapacity: true)
        next = 0
        busy = 0
        guard !waiting.isEmpty else { quit("Nothing left to wait for at \(now) s") }
        let first = waiting.removeFirst()
        micros = max(micros, first.at)
        first.wake.resume()
      }
    }
  }
}
