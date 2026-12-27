import Foundation

/// Two reliable packets with one exposure time. Only the original startup
/// samples can enter buildup. Replays and scan-local pairs are display-only.
public struct SurfacePair: Sendable {
  public static let topic = "surface.v1"
  public let ms: UInt64
  public let depth, still: Data
  public var replay: [(topic: String, data: Data)] {
    [("depth", depth), (Self.topic, still)]
  }

  public init?(depth packet: Packet, timing: PreviewTiming, pose: [Float],
    jpeg: (Int) -> Data?) {
    guard packet.kind == .depth, packet.ms == timing.ms, packet.width == 80,
      packet.height == 60, pose.count == 7,
      packet.indices.contains(where: { (150...10000).contains($0) }),
      let depth = try? packet.encode(), depth.count < 15 * 1024 else { return nil }
    let encoder = JSONEncoder()
    encoder.outputFormatting = .withoutEscapingSlashes
    for width in [320, 240, 160, 96] {
      guard let image = jpeg(width), !image.isEmpty,
        let message = try? encoder.encode(ScanStill(timing: timing, pose: pose, jpeg: image)),
        message.count < 15 * 1024 else { continue }
      ms = packet.ms
      self.depth = depth
      still = message
      return
    }
    return nil
  }
}

public struct SurfaceSchedule: Sendable {
  private var next = 0.0
  private var room: String?
  private var sensor: String?
  private var received = 0
  private var outstanding = Set<UInt64>()
  public init() {}

  // A reconnect retries only missing startup slots, using fresh exposures.
  // A recreated room (even with the same name) cannot have the old pairs.
  public mutating func connected(room: String?, sensor: String) {
    if room == nil || room != self.room || sensor != self.sensor { received = 0 }
    self.room = room
    self.sensor = sensor
    outstanding.removeAll()
  }

  public mutating func sending(_ ms: UInt64) {
    if received + outstanding.count < 2 { outstanding.insert(ms) }
  }

  public mutating func acknowledge(_ ms: UInt64) {
    if outstanding.remove(ms) != nil { received += 1 }
  }

  public mutating func topic(at time: Double, pending: Bool, hz: Int = 2) -> String? {
    guard hz > 0, time >= next else { return nil }
    next = time + 1 / Double(hz)
    guard !pending, received + outstanding.count < 2 else { return SurfacePair.topic }
    return "still"
  }
}
