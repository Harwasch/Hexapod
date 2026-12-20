import Foundation
#if os(iOS)
  import Observation
#endif

/// Stop may leave the transport running for Observe. Never present a late answer
/// on the next recording, even if both requests return the same thumbnail.
#if os(iOS)
  @Observable
#endif
@MainActor public final class PlacePrompt {
  public static let shared = PlacePrompt()
  public private(set) var thumbnail: Data?
  private var active: UUID?
  private var response: AsyncStream<Bool>.Continuation?

  public func begin(_ scanID: UUID) {
    end()
    active = scanID
  }

  public func end() {
    active = nil
    choose(false)
  }

  public func choose(_ existing: Bool) {
    response?.yield(existing)
    response?.finish()
    response = nil
    thumbnail = nil
  }

  public func ask(_ data: Data, for scanID: UUID) async -> Bool {
    guard active == scanID, !Task.isCancelled else { return false }
    choose(false)
    let (stream, reply) = AsyncStream<Bool>.makeStream()
    response = reply
    thumbnail = data
    for await answer in stream { return answer }
    if active == scanID { choose(false) }
    return false
  }
}
