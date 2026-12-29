import Foundation

/// No pending queue. A slow mesh update skips offers until it releases its single slot.
struct MeshAdmission {
  private var busy = false
  private var last = -Double.infinity
  mutating func admit(_ time: Double) -> Bool {
    guard !busy, time - last >= 1.0 / 12 else { return false }
    last = time
    busy = true
    return true
  }
  mutating func complete() { busy = false }
}
