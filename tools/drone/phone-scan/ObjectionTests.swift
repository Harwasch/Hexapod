import DroneKit
import Foundation
import Testing
@testable import DroneSimulated

// Registered before running the new detectors. Old positions are kept for
// comparison. A second, unpublished permutation tests new backgrounds too.
@Test func pictureObjections() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_OBJECTIONS"] == "1" else { return }
  try await withThrowingTaskGroup(of: Void.self) { group in
    for worker in 0..<4 {
      group.addTask {
        for seed in stride(from: 1 + worker, through: 40, by: 4) {
          for kind in ["cord","lamp","edge","door","hand","glass","pole","branch"] {
            try ObjectionTrial.run(kind, seed, held: false)
            try ObjectionTrial.run(kind, seed, held: true)
          }
        }
        for seed in stride(from: 1 + worker, through: 216, by: 4) {
          try ObjectionTrial.run("empty", seed, held: true)
        }
      }
    }
    try await group.waitForAll()
  }
}

@Test func opticalSilenceCannotReportInspection() {
  let camera = SimulatedWorld.pose(at: .zero, yaw: 0)
  for level: UInt8 in [0, 128, 255] {
    let blank = InspectionImage(pose: camera, time: 0,
      luma: Array(repeating: level, count: 256 * 192))
    #expect(!blank.usable)
    #expect(InspectionAlarm.detect([blank,blank,blank], half: 0.8, top: 2).isEmpty)
  }
}
