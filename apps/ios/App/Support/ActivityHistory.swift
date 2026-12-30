import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

struct ActivityHistory: Decodable, Sendable {
  var start: Date?
  var end: Date?
  let elements: [PlaceSnapshot.Element]

  func contains(_ date: Date) -> Bool {
    guard let end else { return false }
    return (start ?? .distantPast) <= date && date <= end
  }

  func version(scan: UUID, at date: Date) -> Int? {
    elements.lazy.filter {
      $0.layer == "real" && $0.class == "mesh-lod" && $0.lod == 0 &&
      $0.hidden != true && !$0.id.contains(":focus:") && $0.version > 0 &&
      $0.createdAt <= date && ($0.supersededAt ?? .distantFuture) > date &&
      $0.evidenceRefs?.dropFirst().first.flatMap(UUID.init(uuidString:)) == scan
    }.map(\.version).max()
  }
}

extension PlaceFeed {
  func history(at date: Date, using transport: any APITransport = URLSessionAPITransport())
    async throws -> ActivityHistory {
    let query = [URLQueryItem(name: "at", value: Date.ISO8601FormatStyle(includingFractionalSeconds: true).format(date))]
    func load(_ path: String) async throws -> ActivityHistory {
      let url = base.appendingPathComponent(path).appending(queryItems: query)
      return try Self.decode(ActivityHistory.self, await read(url, using: transport))
    }
    do { return try await load("history") }
    catch {
      try Task.checkCancellation()
      return try await load("snapshot")
    }
  }

  func mesh(version: Int) -> URLRequest {
    PhoneReads.request(base.appendingPathComponent("previews/\(version)"), configuration: configuration)
  }
}

/// Only two viewers can be mounted. A late completion from a discarded request
/// cannot replace a newer picture.
struct ActivitySwap: Equatable {
  private(set) var showing: ActivityData.Visit?
  private(set) var pending: ActivityData.Visit?

  mutating func request(_ next: ActivityData.Visit?) {
    if next == nil { showing = nil }
    if next?.key == showing?.key {
      showing = next
      pending = nil
    } else { pending = next }
  }

  mutating func ready(_ next: ActivityData.Visit) {
    guard next == pending else { return }
    showing = next
    pending = nil
  }

  var mounted: [ActivityData.Visit] { [showing, pending].compactMap { $0 } }
}
