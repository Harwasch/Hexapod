import DroneKit
import DroneTrack
import Foundation

// The input ends with luma, an arrival clock and optional body velocity.
// No flight pose or reference depth is present in this process.
@main struct Replay {
  static func read(_ n: Int) -> Data {
    var bytes = Data()
    while bytes.count < n {
      let part = FileHandle.standardInput.readData(ofLength: n - bytes.count)
      precondition(!part.isEmpty, "short recording")
      bytes.append(part)
    }
    return bytes
  }

  static func values(_ n: Int) -> [Double] {
    read(8 * n).withUnsafeBytes { Array($0.bindMemory(to: Double.self)) }
  }

  static func lens() -> Lens {
    let a = values(4)
    return Lens(fx: a[0], fy: a[1], cx: a[2], cy: a[3], calibrated: true)
  }

  static func main() async throws {
    let h = values(4)
    let w = Int(h[0]), height = Int(h[1]), camera = lens(), phone = lens()
    var keys = [SpinScan.Keyframe]()
    for _ in 0..<Int(h[2]) {
      let t = values(8), s = sqrt(0.5)
      let q = SIMD4<Double>((t[7]+t[4])*s,(t[6]-t[5])*s,(-t[5]-t[6])*s,(-t[4]+t[7])*s)
      let pose = Pose(position: [t[1],t[3],-t[2]], rotation: q)
      let f = CameraFrame(time: t[0], width: 480, height: 360, luma: Array(read(480*360)), lens: phone)
      let z = read(480*360*4).withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
      keys.append(.init(picture: f, depth: DepthView(time: t[0], width: 480, height: 360,
        metres: z, lens: phone, camera: pose, relativeError: 0.02)))
    }
    let tracker = DroneTracker()
    let profile = DroneProfile(model: "Simulated", simulated: true, halfExtents: .init(repeating: 0.1),
      lens: camera, gimbalRange: -1.4...0.4, fullStick: nil, flightSeconds: 300)
    let spin = SpinScan(vertices: [], triangles: [], keyframes: keys,
      launch: Pose(position: .zero, rotation: [0,0,0,1]))
    try await tracker.begin(scan: spin, profile: profile)
    for i in 0..<Int(h[3]) {
      let t = values(1)[0]
      let f = CameraFrame(time: t, width: w, height: height, luma: Array(read(w*height)), lens: camera)
      let r = await tracker.track(f, telemetry: Telemetry(receivedAt: t, flight: .unknown, gimbalPitch: -Double.pi/4))
      let grid = await tracker.takeDepth()
      guard r.camera != nil else { continue }
      print("p", i, r.confidence)
      if let grid {
        for (j,z) in grid.metres.enumerated() where z > 0 {
          print("d", i, j % grid.width, j / grid.width, grid.width, grid.height, z, grid.relativeError)
        }
      }
    }
  }
}
