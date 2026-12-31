import DroneKit
import DroneSimulated
import Foundation
import Testing

@Test func recordPaths() async throws {
  for id in 0...7 {
    let world = SimulatedWorld(home: id, seed: UInt64(id + 101))
    let scan = world.spinScan(rgb: false)
    let frames = try await sortie(world, scan, seconds: id == 6 ? 300 : 240)
    var data = [Double]()
    for f in frames {
      let v = f.video
      let a = f.telemetry
      data += [f.time, v.time, f.returning ? 1 : 0, a.height!, a.gimbalPitch!]
      for p in [v.body.position, v.velocity, a.velocity!, a.attitude!] { data += [p.x, p.y, p.z] }
      for q in [v.body.rotation, v.camera.rotation] { data += [q.x, q.y, q.z, q.w] }
    }
    try data.withUnsafeBytes {
      try Data($0).write(
        to: URL(
          fileURLWithPath: ProcessInfo.processInfo.environment["OUT"]! + "/replay/path/\(id).f64"))
    }
    print(id, frames.count)
  }
}
