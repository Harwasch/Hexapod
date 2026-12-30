import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Snapshot roster and the camera-owned subset of photo elements. A room
/// photo without an owner is never a substitute for a camera's last picture.
struct PlaceSnapshot: Decodable, Sendable {
  struct Scene: Decodable, Sendable {
    let id: UUID
    var simulated: Bool?
  }
  struct Sensor: Decodable, Sendable, Identifiable {
    let id: UUID
    let name, kind: String
    var aliases: [UUID]?
    var simulated: Bool?
    var camera: Bool { ["tapo", "browser", "camera", "rtsp", "onvif"].contains(kind.lowercased()) }
    var identities: [UUID] { [id] + (aliases ?? []) }
  }
  struct Element: Decodable, Sendable {
    let id: String
    let version: Int
    let layer, `class`: String
    let createdAt: Date
    var supersededAt: Date?
    var evidenceRefs: [String]?
    var hidden: Bool?
    var pose: [Double]?
    var lod: Int?

    var owner: UUID? {
      let parts = id.split(separator: ":")
      if parts.count >= 2, parts[0] == "kf" { return UUID(uuidString: String(parts[1])) }
      return evidenceRefs?.first.flatMap(UUID.init(uuidString:))
    }

    // Same upright quarter turns as the web timeline's usePicture.
    var turns: Int {
      guard let pose, pose.count == 7 else { return 0 }
      let x = pose[3], y = pose[4], z = pose[5], w = pose[6]
      let right = 2 * (x * y + w * z), up = 1 - 2 * (x * x + z * z)
      if abs(up) >= abs(right) { return up >= 0 ? 0 : 2 }
      return right >= 0 ? 3 : 1
    }
  }
  let scene: Scene
  let sensors: [Sensor]
  let elements: [Element]
  var scans: [Scan]?
  var events: [Event]?

  var pictures: [CameraPicture] {
    var latest = [UUID: Element]()
    for item in elements where item.layer == "photo" && item.class == "keyframe" &&
      item.hidden != true && item.supersededAt == nil && item.version > 0 {
      guard let id = item.owner else { continue }
      if let old = latest[id], old.createdAt >= item.createdAt { continue }
      latest[id] = item
    }
    return sensors.filter(\.camera).compactMap { sensor in
      guard let frame = sensor.identities.compactMap({ latest[$0] }).max(by: { $0.createdAt < $1.createdAt })
      else { return nil }
      return CameraPicture(id: sensor.id, name: sensor.name, date: frame.createdAt, version: frame.version,
        turns: frame.turns, simulated: scene.simulated == true || sensor.simulated == true)
    }
  }
}

struct CameraPicture: Identifiable, Sendable {
  let id: UUID
  let name: String
  let date: Date
  let version, turns: Int
  let simulated: Bool

  /// T2KF, 24-byte header, little-endian UInt16 depth grid, then JPEG.
  static func jpeg(_ data: Data) -> Data? {
    guard data.count > 24, data.prefix(4) == Data("T2KF".utf8) else { return nil }
    let start = data.startIndex
    let w = Int(data[start + 4]) + 256 * Int(data[start + 5])
    let h = Int(data[start + 6]) + 256 * Int(data[start + 7])
    guard (1...160).contains(w), (1...120).contains(h) else { return nil }
    let image = data.dropFirst(24 + 2 * w * h)
    guard image.starts(with: [0xff, 0xd8, 0xff]) else { return nil }
    return Data(image)
  }
}

struct PlaceFeed: Sendable {
  let configuration: ServiceConfiguration
  let scene: UUID
  let base: URL

  init?(place: ScanPlace.ID, configuration: ServiceConfiguration) {
    guard case .scene(let id) = place, let root = configuration.sceneRoot,
      !configuration.writeToken.isEmpty else { return nil }
    scene = id
    base = root.appendingPathComponent(id.uuidString)
    self.configuration = configuration
  }

  static func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
    let decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .custom { input in
      let value = try input.singleValueContainer().decode(String.self)
      if let stamp = try? Date.ISO8601FormatStyle(includingFractionalSeconds: true).parse(value) {
        return stamp
      }
      return try Date.ISO8601FormatStyle().parse(value)
    }
    return try decoder.decode(type, from: data)
  }

  func read(_ url: URL, using transport: any APITransport) async throws -> Data {
    var request = PhoneReads.request(url, configuration: configuration)
    request.cachePolicy = .reloadIgnoringLocalCacheData
    let (body, response) = try await transport.data(for: request)
    guard response.statusCode == 200 else { throw APIError.httpStatus(response.statusCode) }
    return body
  }

  func snapshot(using transport: any APITransport = URLSessionAPITransport()) async throws -> PlaceSnapshot {
    let body = try await read(base.appendingPathComponent("snapshot"), using: transport)
    let result = try Self.decode(PlaceSnapshot.self, body)
    guard result.scene.id == scene else { throw APIError.invalidResponse }
    return result
  }

  func preview(_ picture: CameraPicture) -> URLRequest {
    let url = base.appendingPathComponent("previews/\(picture.version)")
      .appending(queryItems: [URLQueryItem(name: "max", value: "480")])
    return PhoneReads.request(url, configuration: configuration)
  }
}
