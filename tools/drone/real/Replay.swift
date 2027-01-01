import DroneKit
import DroneTrack
import Foundation

// The input ends with luma, an arrival clock and optional telemetry.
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

  static func main() async {
    let header = values(6)
    let w = Int(header[0]), h = Int(header[1]), pitch = header[4]
    let camera = lens(), phone = lens()
    var keys = [SpinScan.Keyframe]()
    for _ in 0..<Int(header[2]) {
      let t = values(8)
      let pose = Pose(position: [t[1], t[2], t[3]], rotation: [t[4], t[5], t[6], t[7]])
      let frame = CameraFrame(time: t[0], width: 640, height: 480,
                              luma: Array(read(640 * 480)), lens: phone)
      let depth = read(640 * 480 * 4).withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
      var d = DepthView(time: t[0], width: 640, height: 480, metres: depth, lens: phone,
                        camera: pose, relativeError: header[5])
      d.positionBound = 0.02
      keys.append(.init(picture: frame, depth: d))
    }
    let tracker = DroneTracker()
    let profile = DroneProfile(model: "Recording", simulated: false, halfExtents: .init(repeating: 0.1),
      lens: camera, gimbalRange: -1.6...0.4, fullStick: nil, flightSeconds: 300)
    let space = ScanSpace(outline: [[-100,-100],[100,-100],[100,100],[-100,100]],
                          floor: -10, ceiling: 50, throughDoorways: true)
    let launch = keys.last?.depth.camera ?? Pose(position: .zero, rotation: [0,0,0,1])
    var survey = Survey(volume: Volume(space: space, launch: launch.position))
    let spin = SpinScan(vertices: [], triangles: [], keyframes: keys, launch: launch)
    do { try await tracker.begin(scan: spin, profile: profile) }
    catch { print("refused") }
    for key in keys { survey.observe(key.depth, spin: true) }
    let initial = survey.volume.replayVotes.filter { survey.volume.state($0) == .free }
    survey.volume.replayVotes = initial
    for i in 0..<Int(header[3]) {
      let t = values(10)
      let frame = CameraFrame(time: t[0], width: w, height: h, luma: Array(read(w*h)), lens: camera)
      let telemetry = Telemetry(receivedAt: t[1], flight: .flying,
        height: t[5].isFinite ? t[5] : nil,
        velocity: t[2].isFinite ? SIMD3(t[2], t[3], t[4]) : nil,
        attitude: t[6].isFinite ? SIMD3(t[6], t[7], t[8]) : nil,
        gimbalPitch: t[9].isFinite ? t[9] : pitch)
      let pose = await tracker.track(frame, telemetry: telemetry)
      if pose.usableLock, let c = pose.camera {
        let p = c.position, q = c.rotation
        print("p", i, pose.positionBound(age: 0), p.x, p.y, p.z, q.x, q.y, q.z, q.w)
      }
      if let grid = await tracker.takeDepth() {
        survey.observe(grid)
        for (j, z) in grid.metres.enumerated() where z > 0 {
          print("d", i, j, grid.time, z, grid.relativeError)
        }
      }
    }
    for k in survey.volume.replayVotes.sorted() {
      print("f", k.x, k.y, k.z, initial.contains(k) ? 1 : 0)
    }
    print("end", Int(header[3]))
  }
}
