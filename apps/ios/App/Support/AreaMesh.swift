import Capture
import Foundation
import LiveSplat

/// A bounded preview triangulated from measured Apple depth, never a fabricated ARKit mesh.
struct AreaMesh {
  private(set) var mesh = ScanMesh()

  mutating func add(
    frame: CaptureFrame, width: Int, height: Int, values: [Float], confidence: [UInt8]?
  ) {
    guard width > 1, height > 1, width * height == values.count,
      confidence == nil || confidence?.count == values.count, mesh.vertices.count < 500_000,
      frame.imageWidth * height == frame.imageHeight * width, let pose = MeshPose(frame: frame),
      frame.intrinsics.count == 9
    else { return }
    let k = frame.intrinsics.map(Float.init)
    guard k[0] > 0, k[4] > 0 else { return }
    let scale = Float(frame.imageWidth) / Float(width)
    let step = max(1, width / 48)
    var ids = [UInt32?](repeating: nil, count: values.count)
    for y in stride(from: 0, to: height, by: step) {
      for x in stride(from: 0, to: width, by: step) {
        let i = y * width + x
        let z = values[i]
        guard z.isFinite, z > 0, confidence?[i] != 0 else { continue }
        let u = (Float(x) + 0.5) * scale - 0.5
        let v = (Float(y) + 0.5) * scale - 0.5
        let local = SIMD3((u - k[2]) / k[0], (k[5] - v) / k[4], -1) * z
        ids[i] = UInt32(mesh.vertices.count)
        mesh.vertices.append(pose.position(local))
        guard x >= step, y >= step else { continue }
        let left = i - step
        let up = i - step * width
        let corner = up - step
        for (a, b) in [(up, left), (corner, left)] {
          let c = a == up ? i : up
          guard let ia = ids[a], let ib = ids[b], let ic = ids[c] else { continue }
          let low = min(values[a], values[b], values[c])
          // Reject faces spanning a depth discontinuity wider than three grid spacings.
          guard max(values[a], values[b], values[c]) - low <= 3 * Float(step) * scale * low / k[0]
          else { continue }
          let indices = SIMD3(ia, ib, ic)
          mesh.faces.append(.init(indices, classification: 0))
        }
      }
    }
  }
}
