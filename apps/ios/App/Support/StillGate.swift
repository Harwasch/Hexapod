import Foundation

/// SI units except focal length and smear (sensor pixels). A manual request only
/// bypasses novelty. Neither blurry images nor untracked poses can earn coverage.
struct StillGate {
  var minimumCells = 8
  private(set) var last = -Double.infinity

  static func blur(
    gyro: Double, speed: Double, distance: Double, focal: Double,
    shutter: Double
  ) -> Double? {
    guard (0...0.15).contains(gyro), (0...0.12).contains(speed),
      distance.isFinite, distance > 0, focal > 0, shutter > 0
    else { return nil }
    let pixels = focal * shutter * (gyro + speed / distance)
    return pixels < 1.5 ? pixels : nil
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
