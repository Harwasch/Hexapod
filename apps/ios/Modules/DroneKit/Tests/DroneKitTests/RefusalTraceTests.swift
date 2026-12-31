import Foundation
import Testing
@testable import DroneKit

/// Optional read-only replay of F's original home (seed 2) audit. The recorded
/// queries don't include the new volume. The known floor can DISPROVE it. If
/// the floor stops sufficing, fail rather than infer any unrecorded free space.
private let trace = ProcessInfo.processInfo.environment["DRONE_HOME_TRACE"]
private struct Picture: Decodable {
  struct Fix: Decodable { let body: Pose?; let sigma, bound: Double? }
  struct Refusal: Decodable {
    struct Options: Decodable { let stationaryHalf: SIMD3<Double>?; let conflicts: Bool }
    let age: Double
    let conditions: [String]
    let options: Options?
    let visual, controller: SIMD3<Double>?
    let altitudeError: Double?
  }
  let fix: Fix?
  let refusal: Refusal?
  let turn: Double?
}

@Test(.enabled(if: trace != nil)) func originalRealTrackerHome() throws {
  let bytes = try Data(contentsOf: URL(fileURLWithPath: #require(trace)))
  let rows = bytes.split(separator: 10)
  var causes = [String: Int](), exclusions = [String: Int]()
  var incompatible = 0, nearest = Double.infinity
  for row in rows {
    let picture = try JSONDecoder().decode(Picture.self, from: Data(row))
    guard let refusal = picture.refusal, let cause = refusal.conditions.first else { continue }
    causes[cause, default: 0] += 1
    if refusal.options?.conflicts == true { incompatible += 1 }
    guard cause == "visual direction" || cause == "FC direction" else { continue }
    if abs(picture.turn ?? 0) > 0.1 {
      exclusions["turn", default: 0] += 1
      continue
    }
    guard let visual = refusal.visual, let fc = refusal.controller else {
      exclusions["unpaired", default: 0] += 1
      continue
    }
    let half = try #require(refusal.options?.stationaryHalf)
    let bound = try #require(picture.fix?.bound)
    let body = try #require(picture.fix?.body)
    // Recover the three-sigma velocity term from F's recorded stationary
    // half-extents, including tilt, wind and both occurrences of age.
    let r = hypot(0.14, 0.14)
    let tilt = 1 - (half.x - half.y) / (r - 0.06)
    let allowance = half.x - r - 0.06 * tilt - 0.08 - bound
    let velocityError = (allowance / (0.35 + 2 * refusal.age) - 0.45) / 3
    let pose = PoseEstimate(time: 1, state: .locked, body: body, velocity: visual,
      error: try #require(picture.fix?.sigma), confidence: 1, velocityError: velocityError)
    let check = pose.sweepBound(age: refusal.age, speed: 0, braking: 1.2, wind: 0.45)
    #expect(abs(check - bound - allowance) < 1e-10)
    // Grant every other prerequisite, even a slow history and the smallest
    // positive translation. No speed within the eligible range changes the box.
    guard let area = Transition(profile: transitionProfile, pose: pose, controller: fc,
      age: refusal.age, command: 0.001, discrepancy: try #require(refusal.altitudeError))
    else {
      exclusions["speed or disagreement", default: 0] += 1
      continue
    }
    // Volume.freeTravel closes any airborne probe reaching the floor (Y=0).
    let shortfall = area.map.y - body.position.y
    #expect(shortfall > 0)
    nearest = min(nearest, shortfall)
    exclusions["floor", default: 0] += 1
  }
  #expect(rows.count == 836 && causes.values.reduce(0, +) == 553)
  #expect(causes["visual direction"] == 396 && causes["FC direction"] == 119)
  #expect(exclusions.values.reduce(0, +) == 515 && incompatible == 57)
  print("Simulated, real DroneTracker", causes, exclusions, "minimum floor shortfall m", nearest)
}
