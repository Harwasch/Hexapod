import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

@Test func floorReturnsAtApproachHeight() async throws {
  for height in [0.5, 1.0, 1.3] {
    try await observeFloor(DroneTracker(), height: height, mat: false)
    try await observeFloor(DroneTracker(), height: height, mat: true)
  }
}

private func observeFloor(_ tracker: isolated DroneTracker, height: Double, mat: Bool) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  // Optimistic surveyed floor. Camera close to nadir, within the actual
  // simulated gimbal travel. Do not pass the live render's depth to tracking.
  let pitch = -1.46
  func camera(_ x: Double) -> Pose {
    SimulatedWorld.pose(at: [x, height, 0], yaw: 0, pitch: pitch)
  }
  // Repeat the same motion with a non-repeating two-scale printed
  // surface. Use camera rays to address pigment, never measured depth.
  func image(_ x: Double, _ t: Double) -> SpinScan.Keyframe {
    var frame = world.render(camera: camera(x), time: t, rgb: false)
    if !mat { return frame }
    let k = frame.picture.lens
    var luma = frame.picture.luma
    for j in 0..<270 {
      let y = (0.5 - (Double(j) + 0.5) / 270) / k.fy
      let d = -height / (sin(pitch) + cos(pitch) * y)
      let z = d * (sin(pitch) * y - cos(pitch))
      for i in 0..<480 {
        let u = x + d * ((Double(i) + 0.5) / 480 - 0.5) / k.fx
        func ink(_ scale: Double) -> UInt8 {
          let a = UInt32(truncatingIfNeeded: Int(floor(u * scale)))
          let b = UInt32(truncatingIfNeeded: Int(floor(z * scale)))
          let h = (a &* 0x9e37_79b9) ^ (b &* 0x85eb_ca6b)
          return UInt8(((h ^ (h >> 13)) &* 0xc2b2_ae35) >> 26)
        }
        luma[j * 480 + i] = 28 + 2 * ink(105) + ink(30)
      }
    }
    frame.picture.luma = luma
    return frame
  }
  var scan = SpinScan(vertices: [], triangles: [], keyframes: [], launch: world.launch)
  for x in [-0.15, 0, 0.15] {
    let t = 1 + x
    var view = image(x, t)
    view.depth = world.depth(camera: camera(x), width: 96, height: 54, time: t)
    view.depth.relativeError = 0.008
    view.depth.positionBound = 0.015
    scan.keyframes.append(view)
  }
  try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
  var count = 0
  var reasons = [Int32: Int]()
  var locked = 0
  var readings = AircraftReadings(world: world)
  for i in 0...14 {
    let t = Double(i) * 0.1
    let view = image(-0.18 + t * 0.3, t)
    let packet = Telemetry(
      receivedAt: t, flight: .flying, height: height - world.launch.position.y,
      velocity: [0.3, 0, 0], attitude: .zero, gimbalPitch: pitch)
    var picture = view.picture
    let info = readings.sample(packet, clip: &picture)
    let p = tracker.track(picture, telemetry: info)
    if let stats = tracker.mapStats { reasons[stats.depthReason, default: 0] += 1 }
    if p.usableLock {
      locked += 1
      #expect(distance(p.body!.position - view.depth.camera.position) <= p.positionBound(age: 0))
    }
    guard let map = tracker.takeDepth() else { continue }
    var errors = [Double]()
    for (j, z) in map.metres.enumerated() where z > 0 {
      let x = (2 * (j % map.width) + 1) * 480 / (2 * map.width)
      let y = (2 * (j / map.width) + 1) * 270 / (2 * map.height)
      let truth = view.depth.metres[y * 480 + x]
      if truth > 0 { errors.append(Double((z - truth) / truth)) }
    }
    let rms = sqrt(errors.reduce(0) { $0 + $1 * $1 } / Double(errors.count))
    #expect(!errors.isEmpty)
    #expect(rms <= map.relativeError)
    let radius = map.positionBound! + 2 * height * map.relativeError
    print(
      "Simulated floor", height, "mat", mat, "travel", t * 0.3, "points", errors.count, "RMS", rms,
      "sigma",
      map.relativeError, "pose", map.positionBound!, "radius", radius)
    count += 1
  }
  print("Simulated floor totals", height, "mat", mat, "locked", locked, "maps", count, reasons)
  #expect(count > 0)
}
