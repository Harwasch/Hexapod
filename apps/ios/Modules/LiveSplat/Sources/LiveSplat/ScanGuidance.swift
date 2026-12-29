import Capture

/// The camera meter already smooths motion over time. Clear the text as soon
/// as it returns below the severe blur threshold.
public enum ScanGuidance {
  public static func hint(for level: MotionBlurMeter.Level) -> String? {
    level == .tooFast ? "Slow down" : nil
  }
}
