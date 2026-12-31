import DroneKit
import DroneSimulated
import Foundation
import Testing

// Appended to the historical pilot in an isolated snapshot by record-sites.sh.
@Test func recordSites() async throws {
  for site in SimulatedWorld.Site.allCases {
    for high in [false, true] {
      if high && site != .factory && site != .property { continue }
      let world = SimulatedWorld(site: site, seed: 313)
      let route = try await survey(SimulatedDrone(world: world), site, high: high)
      var path = [Double]()
      for s in route {
        let v = try #require(s.video)
        let a = s.telemetry
        path += [s.now, v.time, a.receivedAt, a.height!, a.gimbalPitch!, s.gps.error]
        for p in [v.body.position, v.velocity, a.velocity!, a.attitude!, s.gps.position] {
          path += [p.x, p.y, p.z]
        }
        for q in [v.body.rotation, v.camera.rotation] { path += [q.x, q.y, q.z, q.w] }
        path += [v.glare ? 1 : 0, s.faults.contains(.gpsJump) ? 1 : 0]
      }
      let key = "\(high ? "high" : "site")-\(site.rawValue)"
      let url = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TRACK_PATHS"]!)
        .appendingPathComponent(key + ".f64")
      try path.withUnsafeBytes { try Data($0).write(to: url, options: .atomic) }
      print(key, route.count, route.map { $0.truth.body.position.y }.max()!)
    }
  }
}
