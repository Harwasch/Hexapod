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

/// MeshScan publishes and snapshots these values under its lock.
struct MeshRenderState<Renderer, Buffer, Matrix> {
  var renderer: Renderer?
  var buffers: [Buffer] = []
  var matrix: Matrix
  var ready: Bool { renderer != nil && !buffers.isEmpty }

  // Metal retains the immutable buffers for each draw, even across overlapping frames.
  func snapshot() -> (renderer: Renderer, buffers: [Buffer], matrix: Matrix)? {
    guard let renderer else { return nil }
    return (renderer, buffers, matrix)
  }
}
