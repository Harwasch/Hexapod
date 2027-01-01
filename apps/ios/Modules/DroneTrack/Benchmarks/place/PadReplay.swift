import DroneKit
import DroneTrack
import Foundation

extension Replay {
  static func pad() async throws {
    let lens = Lens(fx: 0.55, fy: 0.55 * 16 / 9, cx: 0.5, cy: 0.5, calibrated: true)
    let profile = DroneProfile(
      model: "Simulated", simulated: true, halfExtents: .init(0.14, 0.06, 0.14),
      lens: lens, gimbalRange: -1.48...1.05, fullStick: nil, flightSeconds: 720)
    for i in 0..<44 {
      let h = values(8)
      let launch = Pose(position: [h[1], h[2], h[3]], rotation: [h[4], h[5], h[6], h[7]])
      var keys = [SpinScan.Keyframe]()
      for _ in 0..<Int(h[0]) {
        let f = values(7)
        let image = CameraFrame(
          time: f[0], width: Int(f[1]), height: Int(f[2]),
          luma: Array(read(Int(f[1] * f[2]))),
          lens: Lens(fx: f[3], fy: f[4], cx: f[5], cy: f[6], calibrated: true))
        let d = values(16)
        let pose = Pose(position: [d[7], d[8], d[9]], rotation: [d[10], d[11], d[12], d[13]])
        var depth = DepthView(
          time: d[0], width: Int(d[1]), height: Int(d[2]),
          metres: read(Int(d[1] * d[2]) * 4).withUnsafeBytes {
            Array($0.bindMemory(to: Float.self))
          },
          lens: Lens(fx: d[3], fy: d[4], cx: d[5], cy: d[6], calibrated: true), camera: pose,
          relativeError: d[14])
        depth.positionBound = d[15].isFinite ? d[15] : nil
        keys.append(.init(picture: image, depth: depth))
      }
      let scan = SpinScan(vertices: [], triangles: [], keyframes: keys, launch: launch)
      let tracker = DroneTracker()
      var refused = false
      do { try await tracker.begin(scan: scan, profile: profile) } catch { refused = true }
      var locks = 0
      var outside = 0
      for _ in 0...100 {
        let t = values(2)
        let packet = try JSONDecoder().decode(Telemetry.self, from: read(Int(t[1])))
        precondition(packet.flight == .grounded)
        let f = CameraFrame(
          time: t[0], width: 480, height: 270, luma: Array(read(480 * 270)), lens: lens)
        let fix = await tracker.track(f, telemetry: packet)
        if fix.usableLock, let body = fix.body {
          locks += 1
          let delta = body.position - launch.position
          if sqrt((delta * delta).sum()) > fix.positionBound(age: 0) { outside += 1 }
        }
      }
      print(i, keys.count, refused, await tracker.startCheck.goodEnough, locks, outside)
    }
  }
}
