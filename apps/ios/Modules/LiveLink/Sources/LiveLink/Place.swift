import Foundation

public struct PlaceLocation: Encodable, Sendable {
  public let latitude, longitude: Double
  public init(latitude: Double, longitude: Double) {
    self.latitude = (latitude * 10000).rounded() / 10000
    self.longitude = (longitude * 10000).rounded() / 10000
  }
}

/// HTTP uses the worker's T2KF file format. No WebRTC packet changes.
public struct PlaceFrame: Encodable, Sendable {
  public let pose: [Float]
  public let patch: Data
  public init?(pose: [Float], timing: PreviewTiming, depth: Packet, jpeg: Data) {
    guard pose.count == 7, depth.kind == .depth, timing.ms == depth.ms,
      Int(depth.width) * Int(depth.height) == depth.indices.count,
      depth.indices.contains(where: { $0 >= 150 && $0 <= 10000 }), !jpeg.isEmpty
    else { return nil }
    var bytes = Data("T2KF".utf8)
    func write<T: FixedWidthInteger>(_ value: T) {
      withUnsafeBytes(of: value.littleEndian) { bytes.append(contentsOf: $0) }
    }
    write(depth.width)
    write(depth.height)
    for value in timing.k { write(value.bitPattern) }
    for value in depth.indices { write(value) }
    bytes.append(jpeg)
    guard bytes.count <= 300000 else { return nil }
    self.patch = bytes
    self.pose = pose
  }
}

public struct PlaceRequest: Encodable, Sendable {
  public var location: PlaceLocation?
  public var keyframes: [PlaceFrame] = []
  public var choice: String?
  public init(location: PlaceLocation?) { self.location = location }

  public mutating func decide(sceneID: UUID, ask: () async -> Bool) async {
    guard choice == nil else { return }
    choice = await ask() ? sceneID.uuidString : "new"
  }

  public func start(_ id: UUID, placeID: UUID? = nil) throws -> Data {
    struct Start: Encodable {
      let scanId: UUID
      let name = "iPhone scan"
      let placeId: UUID?
      let provisional: Bool
      let location: PlaceLocation?
      let keyframes: [PlaceFrame]
    }
    return try JSONEncoder().encode(
      Start(scanId: id, placeId: placeID, provisional: placeID == nil,
        location: location, keyframes: Array(keyframes.prefix(1))))
  }
}
