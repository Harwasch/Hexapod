import Foundation

enum ScanReadiness: String, Error {
  case waitingForMesh, waitingForDepth, ready

  init(model: Bool, mesh: Bool, ready: Bool) {
    self = model && !mesh ? .waitingForMesh : ready ? .ready : .waitingForDepth
  }
}

/// A manual request bypasses only novelty. Gyro plus translation is an
/// upper bound (they can cancel) and is useful for diagnostics, not a veto.
struct StillGate {
  var minimumCells = 8
  private(set) var last = -Double.infinity

  static func prediction(
    gyro: Double, speed: Double, distance: Double, focal: Double,
    shutter: Double
  ) -> Double? {
    guard gyro >= 0, speed >= 0, distance > 0, focal > 0, shutter > 0 else { return nil }
    let pixels = focal * shutter * (gyro + speed / distance)
    return pixels.isFinite ? pixels : nil
  }

  // Downsample spatially by taking a grid of small native-resolution tiles.
  // Within each tile pool three parallel scan lines to suppress ISO noise.
  // For a linear edge ramp, contrast / peak gradient is its width in sensor
  // pixels. Use the strongest edge per tile and a median across textured tiles.
  static func edgeWidth(luma: UnsafeBufferPointer<UInt8>, width: Int, height: Int,
    pitch: Int) -> Double?
  {
    guard width >= 64, height >= 64, pitch >= width, height <= luma.count / pitch else { return nil }
    var widths: [Double] = []
    for row in 0..<8 {
      for col in 0..<12 {
        let x = (width - 32) * (2 * col + 1) / 24
        let y = (height - 32) * (2 * row + 1) / 16
        let base = y * pitch + x
        var best = 0, gradient = 0
        for (step, across) in [(1, pitch), (pitch, 1)] {
          for line in stride(from: 1, through: 30, by: 3) {
            func pooled(_ j: Int) -> Int {
              let i = base + line * across + j * step
              return Int(luma[i - across]) + Int(luma[i]) + Int(luma[i + across])
            }
            for j in 0..<27 {
              let contrast = abs(pooled(j + 5) - pooled(j))
              guard contrast >= 3 * 32, contrast > best else { continue }
              var peak = 0
              for k in j..<(j + 5) { peak = max(peak, abs(pooled(k + 1) - pooled(k))) }
              best = contrast
              gradient = peak
            }
          }
        }
        if gradient > 0 { widths.append(max(1, Double(best) / Double(gradient))) }
      }
    }
    guard widths.count >= 4 else { return nil }
    return widths.sorted()[widths.count / 2]
  }

  mutating func admit(time: Double, manual: Bool, cells: Int) -> Bool {
    guard time.isFinite, time - last >= 1, manual || cells >= minimumCells else { return false }
    last = time
    return true
  }
}

/// ARKit can still deliver queued video frames after a format switch. Do not let
/// those frames reject mesh support or count toward the new format's depth probe.
struct ScanFormatChange {
  private var previous: SIMD2<Int>?
  private let target: SIMD2<Int>

  init(from: SIMD2<Int>?, to: SIMD2<Int>) {
    previous = from == to ? nil : from
    target = to
  }

  mutating func stale(_ size: SIMD2<Int>) -> Bool {
    if size == target { previous = nil }
    return size == previous
  }
}
