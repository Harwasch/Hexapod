/// ARKit images are landscape-right whatever way the phone is held. The live track
/// carries clockwise rotation metadata (WebRTC video orientation) so viewers show
/// portrait as portrait, while pixels, intrinsics and depth stay in sensor space.
enum PreviewRotation {
  /// `x`, `y`: world up (+Y) expressed in the camera's image axes, i.e. the Y
  /// components of the camera-to-world X and Y columns. Holds the previous answer
  /// until another side leads by `margin`, so a tilted phone does not flicker.
  static func degrees(upX x: Float, upY y: Float, previous: Int? = nil, margin: Float = 0.2) -> Int {
    guard x.isFinite, y.isFinite, abs(x) + abs(y) > 0.3 else { return previous ?? 90 }
    let candidates: [(Int, Float)] = [(0, y), (90, -x), (180, -y), (270, x)]
    let best = candidates.max { $0.1 < $1.1 }!
    if let previous, let held = candidates.first(where: { $0.0 == previous }), best.1 - held.1 < margin {
      return previous
    }
    return best.0
  }
}
