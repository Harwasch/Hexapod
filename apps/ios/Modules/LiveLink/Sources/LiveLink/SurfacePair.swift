import Foundation

/// Two reliable packets with one exposure time. Only the original startup
/// samples can enter buildup. Replays and scan-local pairs are display-only.
public struct SurfacePair: Sendable {
  public static let topic = "surface.v1"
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
      self.depth = depth
      still = message
      return
    }
    return nil
  }
}

public struct SurfaceSchedule: Sendable {
  private var next = 0.0
  private var startup = 2
  public init() {}

  public mutating func topic(at time: Double, pending: Bool) -> String? {
    guard time >= next else { return nil }
    next = time + 0.5
    guard !pending, startup > 0 else { return SurfacePair.topic }
    startup -= 1
    return "still"
  }
}
