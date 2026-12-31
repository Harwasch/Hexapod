import DroneSimulated
import Foundation
import Testing

// Vary geometry, textures and noise independently from the original flights.
// Keep the recorded pilot, timestamps, adverse events and scoring gates.
@Test(.enabled(if: ProcessInfo.processInfo.environment["WIDE_OUT"] != nil))
func wideSeeds() async throws {
  let env = ProcessInfo.processInfo.environment
  let directory = try #require(env["WIDE_OUT"])
  let seeds = (env["SEEDS"] ?? "0,1,2,3").split(separator: ",")
  for item in seeds {
    let batch = try #require(UInt64(item))
    for id in 0..<10 {
      let seed = 0x9e37_79b9 &* (batch &* 10 &+ UInt64(id) &+ 1)
      do {
        if id < 8 {
          try await runHome(id, directory, 360, seed: seed)
        } else {
          try await outdoorRun(id == 8 ? .factory : .property, directory, high: true, seed: seed)
        }
      } catch {
        Issue.record("World \(id) seed \(seed) failed \(error)")
      }
    }
  }
}
