import Foundation

/// Decay bytes and elapsed time together. Parallel ETags often arrive in one burst:
/// dividing each part by its inter-callback time would give enormous speed spikes.
struct UploadMeter: Codable, Equatable, Sendable {
  let started: Date
  private var sampled: Date
  private var logged: Date
  private var bytes: Double = 0
  private var seconds: Double = 0
  var retries = 0

  init(now: Date) {
    started = now
    sampled = now
    logged = now
  }

  mutating func confirmed(_ count: UInt64, now: Date) {
    let interval = max(0, now.timeIntervalSince(sampled))
    let weight = exp(-interval / 15)
    bytes = weight * bytes + Double(count)
    seconds = weight * seconds + interval
    sampled = now
  }

  func rate(now: Date) -> Double? {
    guard seconds >= 1, bytes > 0, now.timeIntervalSince(sampled) < 60 else { return nil }
    return bytes / seconds
  }

  mutating func log(now: Date, confirmed: UInt64, parts: Int, complete: Bool) -> String? {
    guard complete || now.timeIntervalSince(logged) >= 60 else { return nil }
    logged = now
    let elapsed = max(0, now.timeIntervalSince(started))
    let average = elapsed > 0 ? Double(confirmed) / elapsed / 1_000_000 : 0
    return String(format: "bytes=%llu seconds=%.1f MB/s=%.2f parts=%d retries=%d",
      confirmed, elapsed, average, parts, retries)
  }
}
