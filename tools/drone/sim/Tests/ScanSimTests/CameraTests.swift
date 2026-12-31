import DroneExplore
import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

@testable import ScanSim

@Test func directCameraSpinDoesNotGiveTheTrackerDistantDepth() {
  let world = SimulatedWorld(site: .factory, seed: 2)
  let scan = CameraControl.scan(world)
  #expect(
    scan.keyframes.suffix(6).allSatisfy {
      $0.depth.metres.allSatisfy { $0 <= 5 } && $0.picture.time == $0.depth.time
    })
}

/// Optional long diagnostic. Run a single simulated flight per process.
/// This arm uses real visual tracking without the HEVC transport in F.
@Test(.enabled(if: ProcessInfo.processInfo.environment["SCAN_CAMERA"] != nil))
func cameraFlight() async throws {
  let env = ProcessInfo.processInfo.environment
  guard let site = env["SCAN_CAMERA"], let out = env["SCAN_RESULT"] else {
    throw DroneFailure.refused("Specify site and result path")
  }
  let world: SimulatedWorld
  switch site {
  case "home": world = SimulatedWorld(home: 1, seed: 2)
  case "factory": world = try SimulatedWorld(site: .factory, seed: 2).launching(at: [2, -5])
  case "ranch": world = try SimulatedWorld(site: .property, seed: 2).launching(at: [20, 32.5])
  default: throw DroneFailure.refused("Unknown site")
  }
  let baseline = env["SCAN_BASELINE"] == "1"
  var plan = Campaign(world: world, launches: [world.launch.position])
  let result = try await run(
    world, fault: nil, output: nil, trace: true, campaign: &plan,
    configuration: Configuration(directBaseline: baseline), real: DroneTracker(),
    explorer: DroneExplorer(trackerAware: !baseline))
  try JSONEncoder().encode(result).write(to: URL(fileURLWithPath: out), options: .atomic)
  #expect(!result.contact && result.landed)
}

@Test func cameraCaptureAndLaunchNeedPrecisionAtUse() {
  let body = SimulatedWorld.pose(at: .zero, yaw: 0)
  var pose = PoseEstimate(
    time: 1, state: .locked, body: body, camera: body,
    error: 0.09, confidence: 1, velocityError: 0.1)
  #expect(pose.canCapture(at: 1))
  #expect(!pose.canCapture(at: 1.2))
  pose.camera = nil
  #expect(!pose.canCapture(at: 1))
  pose.camera = body
  pose.source = .gps
  #expect(!pose.canCapture(at: 1))
}
