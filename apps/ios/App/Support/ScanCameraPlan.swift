import Foundation

/// The session a scan mode needs, chosen when the camera opens or the mode changes,
/// never at Record. Re-running ARKit while the writer starts changes the frame size
/// under it (the first Mesh scan after a cold start failed about 1 s in).
struct ScanCameraPlan: Equatable, Sendable {
  enum Format: String, Sendable { case still, fourK, standard }
  var mesh: Bool
  var format: Format

  /// Mesh mode records with reconstruction and ARKit's high-resolution still format.
  /// Splat keeps its video format; reconstruction runs whenever the device allows it.
  static func make(model: Bool, meshAllowed: Bool, fourK: Bool) -> ScanCameraPlan {
    if model && meshAllowed { return ScanCameraPlan(mesh: true, format: .still) }
    return ScanCameraPlan(mesh: meshAllowed, format: fourK ? .fourK : .standard)
  }

  /// Record re-runs only when the running session could not take this plan earlier,
  /// and then before the writer exists (readiness waits for the new stream).
  static func rerunAtStart(running: ScanCameraPlan?, wanted: ScanCameraPlan) -> Bool {
    running != wanted
  }
}

/// The writer locks the frame size only once it is stable, and skips (never fails on)
/// frames of any other size afterwards. A size change must not end a scan.
struct FrameSizeGate: Sendable {
  enum Verdict: Equatable { case settle, start, write, skip }
  static let settleFrames = 3
  private(set) var size: SIMD2<Int>?
  private var candidate: SIMD2<Int>?
  private var streak = 0

  mutating func admit(width: Int, height: Int) -> Verdict {
    let next = SIMD2(width, height)
    if let size { return size == next ? .write : .skip }
    guard width > 0, height > 0 else { return .settle }
    if candidate == next { streak += 1 } else { candidate = next; streak = 1 }
    guard streak >= Self.settleFrames else { return .settle }
    size = next
    return .start
  }
}
