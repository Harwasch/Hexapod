import Foundation

/// Coarse GPS (four decimals, about 11 m) with its accuracy and the compass heading
/// (degrees from true north) taken together with it. Nil fields are left out.
public struct PlaceLocation: Encodable, Sendable, Equatable {
  public let latitude, longitude: Double
  public var horizontalAccuracyM: Double?
  public var headingDeg: Double?
  public var headingAccuracyDeg: Double?
  public init(latitude: Double, longitude: Double, horizontalAccuracyM: Double? = nil,
    headingDeg: Double? = nil, headingAccuracyDeg: Double? = nil) {
    self.latitude = (latitude * 10000).rounded() / 10000
    self.longitude = (longitude * 10000).rounded() / 10000
    self.horizontalAccuracyM = horizontalAccuracyM.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
    // A heading without its accuracy (or a negative, invalid accuracy) is not sent.
    if let headingDeg, let headingAccuracyDeg, headingDeg.isFinite, headingAccuracyDeg.isFinite,
      headingAccuracyDeg >= 0, (0..<360).contains(headingDeg) {
      self.headingDeg = headingDeg
      self.headingAccuracyDeg = headingAccuracyDeg
    }
  }
}

/// Which AR world a scan starts in (claude/place-scenes start payload). The phone only
/// reports; placing the scan in the place is the server's job.
public struct ScanSession: Codable, Sendable, Equatable {
  /// One id per ARSession, reused when the session is restored from a saved ARWorldMap.
  public var arSessionId: UUID
  /// The scan whose saved map this session loaded; nil for a fresh session.
  public var previousScanId: UUID?
  /// Metres walked since that scan stopped; nil because the camera pauses after Stop.
  public var walkedM: Double?
  /// Relocalizing or limited-tracking episodes since that scan.
  public var trackingResets: Int?
  public var relocalized: Bool?
  public var relocalizedAt: Date?
  public init(arSessionId: UUID, previousScanId: UUID? = nil, walkedM: Double? = nil,
    trackingResets: Int? = nil, relocalized: Bool? = nil, relocalizedAt: Date? = nil) {
    self.arSessionId = arSessionId
    self.previousScanId = previousScanId
    self.walkedM = walkedM
    self.trackingResets = trackingResets
    self.relocalized = relocalized
    self.relocalizedAt = relocalizedAt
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
  /// Sent with the start call only, never with match.
  public var session: ScanSession?
  public init(location: PlaceLocation?) { self.location = location }
  private enum CodingKeys: String, CodingKey { case location, keyframes, choice }

  public mutating func decide(sceneID: UUID, ask: () async -> Bool) async {
    guard choice == nil else { return }
    choice = await ask() ? sceneID.uuidString : "new"
  }

  public func start(_ id: UUID, placeID: UUID? = nil) throws -> Data {
    struct Start: Encodable {
      let scanId: UUID
      let name = "iPhone scan"
      let placeId: UUID?
      let choice: String?
      let location: PlaceLocation?
      let keyframes: [PlaceFrame]
      let session: ScanSession?
      enum CodingKeys: String, CodingKey { case scanId, name, placeId, provisional, choice, location, keyframes }
      func encode(to encoder: any Encoder) throws {
        var values = encoder.container(keyedBy: CodingKeys.self)
        try values.encode(scanId, forKey: .scanId)
        try values.encode(name, forKey: .name)
        try values.encodeIfPresent(placeId, forKey: .placeId)
        try values.encode(choice == nil, forKey: .provisional)
        try values.encodeIfPresent(choice, forKey: .choice)
        try values.encodeIfPresent(location, forKey: .location)
        try values.encode(keyframes, forKey: .keyframes)
        // Flattened into the start body, as the place-scenes schema lists them.
        try session?.encode(to: encoder)
      }
    }
    let encoder = JSONEncoder()
    encoder.dateEncodingStrategy = .iso8601
    return try encoder.encode(
      Start(scanId: id, placeId: placeID, choice: placeID == nil && choice == "new" ? "new" : nil,
        location: location, keyframes: Array(keyframes.prefix(1)), session: session))
  }
}
