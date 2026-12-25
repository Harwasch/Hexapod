import Foundation

/// Rolls per-frame worker time into one sample per window (about 1 Hz), so the journal
/// shows whether per-frame cost grows with scan length. Worker queue only.
struct ScanPerfMeter {
  struct Sample: Equatable {
    let time: Double
    let fps: Double
    let ms: Double
  }
  let window: Double
  private var start: Double?
  private var frames = 0
  private var busy = 0.0
  init(window: Double = 1) { self.window = window }

  /// `time` is the frame time in seconds; `seconds` the work it took.
  mutating func record(time: Double, seconds: Double) -> Sample? {
    guard time.isFinite, seconds.isFinite, seconds >= 0 else { return nil }
    guard let first = start, time >= first else {
      start = time
      frames = 1
      busy = seconds
      return nil
    }
    frames += 1
    busy += seconds
    let span = time - first
    guard span >= window else { return nil }
    let sample = Sample(time: time, fps: Double(frames - 1) / span, ms: 1000 * busy / Double(frames))
    start = time
    frames = 0
    busy = 0
    return sample
  }
}
