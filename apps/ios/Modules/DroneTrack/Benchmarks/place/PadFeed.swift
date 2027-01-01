import DroneKit
import DroneSimulated
import Foundation

struct Site {
  let world: SimulatedWorld
}

@main struct PadFeed {
  static func send(_ fields: [Double]) {
    fields.withUnsafeBytes { FileHandle.standardOutput.write(Data($0)) }
  }

  static func run(_ world: SimulatedWorld) async throws {
    let site = Site(world: world)
    let scan = try site.finishWalk(site.padWalk(), pictures: false).padSpin
    let p = scan.launch.position
    let q = scan.launch.rotation
    send([Double(scan.keyframes.count), p.x, p.y, p.z, q.x, q.y, q.z, q.w])
    for key in scan.keyframes {
      let f = key.picture
      let d = key.depth
      let v = d.camera.position
      let r = d.camera.rotation
      send([f.time, Double(f.width), Double(f.height), f.lens.fx, f.lens.fy, f.lens.cx, f.lens.cy])
      FileHandle.standardOutput.write(Data(f.luma))
      send([
        d.time, Double(d.width), Double(d.height), d.lens.fx, d.lens.fy, d.lens.cx, d.lens.cy,
        v.x, v.y, v.z, r.x, r.y, r.z, r.w, d.relativeError, d.positionBound ?? .nan,
      ])
      d.metres.withUnsafeBytes { FileHandle.standardOutput.write(Data($0)) }
    }
    let drone = SimulatedDrone(world: world, clock: .virtual)
    _ = await drone.connect()
    var state = await drone.advance(by: 0.25)
    var sensor = try VirtualCamera(seed: world.seed)
    for _ in 0...100 {
      precondition(state.flight == .grounded)
      let (frame, _) = try sensor.expose(state.truth.picture(), outdoor: world.wind != .zero)
      state = await drone.advance(by: 0.1)
      let telemetry = try JSONEncoder().encode(state.telemetry)
      send([frame.time + 0.08, Double(telemetry.count)])
      FileHandle.standardOutput.write(telemetry)
      FileHandle.standardOutput.write(Data(frame.luma))
    }
  }

  static func main() async throws {
    for seed in UInt64(1)...8 {
      try await run(SimulatedWorld(home: Int(seed % 8), seed: seed))
    }
    for seed in UInt64(1)...18 {
      try await run(SimulatedWorld(site: .factory, seed: seed).launching(at: [2, -5]))
    }
    for seed in UInt64(1)...18 {
      try await run(SimulatedWorld(site: .property, seed: seed).launching(at: [20, 32.5]))
    }
  }
}
