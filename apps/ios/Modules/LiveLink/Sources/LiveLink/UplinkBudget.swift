/// One controller per scan. Callers supply aggregate segment goodput, including
/// request overhead. A probe buys another lane only while that improves delivery.
public struct UplinkBudget: Sendable {
  public enum Heat: Sendable { case nominal, fair, serious, critical }

  public struct Plan: Sendable {
    public let uploads, maxBytes: Int
    public let pacing: Double?
    public let shapeHz, pairsHz: Int
    public let sharp: Bool
    public let videoBitrate, width: Int
    public let depth, movie: Bool
    public var stopped: Bool { uploads == 0 }
  }

  private let now: @Sendable () -> ContinuousClock.Instant
  private var tick: ContinuousClock.Instant
  private var probeAfter: ContinuousClock.Instant
  private var lanes = 1
  private var drops: [ContinuousClock.Instant] = []
  private var previous: Double?
  private var sample: Double?
  private var rate: Double?
  private var pacing: Double?
  private var retryAt: ContinuousClock.Instant?
  private var previewCost = 0.0
  private var congested = false
  private var rttAt: ContinuousClock.Instant?
  private var best = Double.infinity
  private var drainingUntil: ContinuousClock.Instant
  private var behind = 0.0
  private var pressureAt: ContinuousClock.Instant
  public var heat = Heat.nominal
  public var lowPower = false
  public var cellular = false
  public var allowCellular = false
  /// Measured encoded view size times the picker's current refill rate.
  public var sharpBytesPerSecond = 0.0

  public init(now: @escaping @Sendable () -> ContinuousClock.Instant = { .now }) {
    self.now = now
    tick = now()
    probeAfter = tick
    drainingUntil = tick
    pressureAt = tick
  }

  public mutating func goodput(bytesPerSecond: Double) {
    guard bytesPerSecond.isFinite, bytesPerSecond > 0 else { return }
    sample = bytesPerSecond
  }

  private mutating func backOff(for delay: Duration) {
    lanes = 1
    previous = nil
    sample = nil
    rate = nil
    drainingUntil = max(drainingUntil, now() + delay)
    probeAfter = drainingUntil + .seconds(1)
  }

  public mutating func roomRTT(seconds: Double) {
    guard seconds.isFinite, seconds > 0 else { return }
    best = min(best, seconds)
    // Leave a full sampling interval for the existing queue to drain.
    rttAt = now()
    congested = seconds > max(best * 1.5, best + 0.05)
    if congested {
      // Restart below the delivery rate, then probe upward again. Lost
      // feedback cannot leave the archive permanently suspended.
      if let measured = sample ?? rate {
        pacing = measured + previewCost
        retryAt = now() + .seconds(10)
      }
      previous = nil
      lanes = max(1, lanes - 1)
      rate = nil
      sample = nil
    }
  }

  public mutating func reliableWait(_ delay: Duration) {
    if delay > .milliseconds(200) { backOff(for: .seconds(1)) }
  }

  public mutating func failed() { backOff(for: .seconds(2)) }

  public mutating func droppedFrame() {
    let time = now()
    drops.removeAll { time - $0 >= .seconds(2) }
    drops.append(time)
    // Retain the two most recent drops so a continuing burst extends the pause.
    if drops.count == 3 {
      drops.removeFirst()
      backOff(for: .seconds(2))
    }
    previous = nil
  }

  public mutating func pressure(seconds: Double) {
    guard seconds.isFinite, seconds >= 0 else { return }
    pressureAt = now()
    behind = seconds
    if behind > 3 { backOff(for: .seconds(1)) }
  }

  private mutating func advance(_ time: ContinuousClock.Instant) {
    if let rttAt, time - rttAt > .seconds(2) { congested = false }
    if time - pressureAt > .seconds(5) { behind = 0 }
    guard time - tick >= .seconds(1) else { return }
    tick = time
    guard let sample else { return }
    self.sample = nil
    rate = sample
    guard drops.isEmpty, time >= probeAfter, time >= drainingUntil, behind < 1,
      !lowPower, heat != .serious, heat != .critical
    else { return }
    if let retryAt, time >= retryAt {
      // Periodically lift pacing entirely to find a recovered or faster path.
      pacing = nil
      self.retryAt = nil
      previous = nil
    }
    if let previous, sample <= previous {
      lanes = max(1, lanes - 1)
      self.previous = nil
      probeAfter = time + .seconds(4)
    } else if lanes < 4 {
      previous = sample
      lanes += 1
    } else {
      previous = nil
    }
  }

  public mutating func plan() -> Plan {
    let time = now()
    drops.removeAll { time - $0 >= .seconds(2) }
    advance(time)
    if heat == .critical {
      return Plan(
        uploads: 0, maxBytes: 0, pacing: nil, shapeHz: 0, pairsHz: 0, sharp: false,
        videoBitrate: 0, width: 0, depth: false, movie: false)
    }
    let limited = heat == .serious || lowPower
    let draining = congested || time < drainingUntil || behind > 3
    // Keep pose and geometry responsive first. Two small pairs and the
    // minimum video profile survive congestion. Price sharp stills separately
    // from the lossy preview, using their measured size at the recorder.
    let mbps = draining ? 0 : ((pacing ?? rate).map { $0 / 125_000 } ?? 3)
    let shape = mbps >= 6 ? 30 : (mbps >= 2 ? 20 : 10)
    let pairs = mbps >= 7 ? 5 : (mbps >= 3 ? 3 : 2)
    let afterPhotos = mbps - sharpBytesPerSecond / 125_000
    let video = afterPhotos >= 24 ? 6_000_000 : (afterPhotos >= 12 ? 2_000_000 : 500_000)
    let bitrate = limited ? max(500_000, video / 2) : video
    let width = bitrate >= 6_000_000 ? 1920 : (bitrate >= 2_000_000 ? 1280 : 640)
    // Around one second of work on a slow link. No cap on aggregate goodput.
    let bytes = min(Double(8 << 20), max(Double(256 << 10), rate ?? Double(8 << 20)))
    let shapeHz = limited ? shape / 2 : shape
    let pairsHz = limited ? max(2, pairs / 2) : pairs
    // Budget the room before pacing HTTP. Account for a pose, a full
    // detail packet (~12 KiB) and the 80x60 depth + capped JPEG pairs.
    previewCost = Double(bitrate) / 8 + Double(shapeHz * 12622 + pairsHz * 24576 + 30 * 38)
    let spare = pacing.map { max(32_768, ($0 - previewCost) * 0.97) }
    // Don't start a non-preemptible 4 MiB payload if it would occupy the
    // link through the next sharp view. Depth gets first claim on spare slots.
    let movieFits = sharpBytesPerSecond == 0 || afterPhotos * 125_000 >= Double(4 << 20)
    let available = limited ? lanes / 2 : lanes
    return Plan(
      uploads: max(1, available - (drops.isEmpty ? 0 : 1)),
      maxBytes: Int(bytes), pacing: spare, shapeHz: shapeHz,
      pairsHz: pairsHz, sharp: !draining,
      videoBitrate: bitrate, width: width, depth: !draining,
      movie: movieFits && !draining && !limited && (!cellular || allowCellular))
  }
}
