import Foundation
#if os(iOS)
  import Observation
#endif

/// What the Join / New prompt shows: the matched place, the new scan drawn over it,
/// and, for a strong fit, how many seconds until it joins on its own.
public struct PlaceOffer: Sendable, Equatable {
  public let thumbnail: Data
  public let overlay: Data?
  public let autoJoin: Double?
  public init(thumbnail: Data, overlay: Data? = nil, autoJoin: Double? = nil) {
    self.thumbnail = thumbnail
    self.overlay = overlay
    self.autoJoin = autoJoin
  }
}

/// Stop may leave the transport running for Observe. Never present a late answer
/// on the next recording, even if both requests return the same thumbnail.
#if os(iOS)
  @Observable
#endif
@MainActor public final class PlacePrompt {
  public static let shared = PlacePrompt()
  public private(set) var offer: PlaceOffer?
  public var thumbnail: Data? { offer?.thumbnail }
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
    offer = nil
  }

  public func ask(_ data: Data, for scanID: UUID) async -> Bool {
    await ask(PlaceOffer(thumbnail: data), for: scanID)
  }

  public func ask(_ next: PlaceOffer, for scanID: UUID) async -> Bool {
    guard active == scanID, !Task.isCancelled else { return false }
    choose(false)
    let (stream, reply) = AsyncStream<Bool>.makeStream()
    response = reply
    offer = next
    for await answer in stream { return answer }
    if active == scanID { choose(false) }
    return false
  }
}
