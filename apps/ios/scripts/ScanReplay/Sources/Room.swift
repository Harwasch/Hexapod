import Capture
import Foundation

func roomDepth(x: Double, y: Double, dx: Double, dy: Double) -> Float {
  var d = min(2.65, ((dx < 0 ? -2.7 : 2.7) - x) / dx, ((dy < 0 ? 0 : 2.6) - y) / dy)
  if abs(x + 1.65 * dx) < 0.85, y + 1.65 * dy < 1.05 { d = min(d, 1.65) }
  if x + 2 * dx > 1.9 { d = min(d, 2) }
  return Float(d)
}

/// Eight seconds walking past a wall with a low cabinet and a doorway return.
func makeRoom(_ directory: URL) throws {
  let w = 160, h = 120
  let encoder = JSONEncoder()
  var log = Data()
  for index in 0...80 {
    let t = Double(index) / 10
    let x = (t - 4) * 0.4
    let y = 1.4 + 0.04 * sin(t * 5)
    var depth: [Float] = []
    var mask: [UInt8] = []
    for row in 0..<h {
      for col in 0..<w {
        let dx = (Double(col) + 0.5 - 80) / 120
        let dy = (60 - Double(row) - 0.5) / 120
        depth.append(roomDepth(x: x, y: y, dx: dx, dy: dy))
        mask.append(col < 4 ? 0 : (col < 20 ? 1 : 2))
      }
    }
    let plane = DepthReference(file: "d\(index).f32z", confidence: "c\(index).u8z", width: w, height: h)
    try depth.withUnsafeBytes {
      try DepthCodec.depth.encode($0, width: w, height: h, rowBytes: w * 4)
    }.write(to: directory.appendingPathComponent(plane.file))
    try mask.withUnsafeBytes {
      try DepthCodec.confidence.encode($0, width: w, height: h, rowBytes: w)
    }.write(to: directory.appendingPathComponent(plane.confidence))
    let frame = CaptureFrame(index: index, timestamp: t,
      transform: [1,0,0,x, 0,1,0,y, 0,0,1,0, 0,0,0,1],
      intrinsics: [1440,0,960, 0,1440,720, 0,0,1], imageWidth: 1920, imageHeight: 1440,
      trackingState: "normal", depth: plane, exposure: .init(durationS: 1.0 / 250))
    log.append(try encoder.encode(frame))
    log.append(10)
  }
  try log.write(to: directory.appendingPathComponent("frames.jsonl"))
}
