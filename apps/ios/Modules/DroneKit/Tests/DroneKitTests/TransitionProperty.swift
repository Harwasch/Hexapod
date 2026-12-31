import Foundation
import Testing
@testable import DroneKit

private typealias Vector = SIMD3<Double>
private struct Dice {
  var state: UInt64 = 0xA6_FC_2026
  mutating func next() -> Double {
    state = state &* 6364136223846793005 &+ 1442695040888963407
    return Double(state >> 11) * 0x1p-53
  }
  mutating func unit() -> Vector {
    let angle = next() * 2 * Double.pi
    let y = 2 * next() - 1
    let r = (1 - y*y).squareRoot()
    return [r*cos(angle), y, r*sin(angle)]
  }
}

private enum Limit: String, CaseIterable {
  case wall, unknown, floor, roof, ceiling, heightLimit, outline, exclusion

  var toward: Vector {
    switch self {
    case .wall, .outline: [1,0,0]
    case .unknown, .exclusion: [0,0,-1]
    case .floor: [0,-1,0]
    default: [0,1,0]
    }
  }
}

private struct Trial {
  let limit: Limit
  let age, positionError, visualError: Double
  let visual, fc, target: Vector
  let offset: Double
  let mode: Int
  let turn, lossFraction: Double
  let returning: Bool

  init(_ i: Int, _ rng: inout Dice) {
    limit = Limit.allCases[i % Limit.allCases.count]
    age = rng.next() * 0.24
    positionError = 0.01 + rng.next() * 0.06
    visualError = 0.05 + rng.next() * 0.06
    // Both sides of refusal, with one in six cases further into open air.
    offset = i % 6 == 5 ? 0.11 + rng.next() : rng.next() * 0.15 - 0.05
    mode = Int(rng.next() * 5)
    lossFraction = rng.next()
    turn = rng.next() < 0.5 ? 0 : (rng.next() < 0.5 ? -0.1 : 0.1)
    returning = rng.next() < 0.5
    let direction = rng.unit()
    target = direction * (0.04 + rng.next() * 0.45)
    let axis = rng.next() < 0.33 ? -direction : rng.unit()
    let primary = axis * (0.04 + rng.next() * (mode <= 1 ? 0.08 : 0.38))
    switch mode {
    case 0: visual = .zero; fc = primary // stuck camera speed
    case 1: visual = primary; fc = .zero // stuck controller speed
    case 2: visual = primary; fc = primary + rng.unit() * 0.06 // lag
    case 3: visual = primary; fc = primary + limit.toward * 0.03 // bias
    default: visual = primary; fc = primary
    }
  }

  var oldVeto: Bool {
    let direction = target / length(target)
    return [visual, fc].contains { v in
      length(v) > 0.03 && (direction * v).sum() < length(v) * cos(0.1)
    }
  }

  var kind: String {
    let opposite = (target * visual).sum() < 0 || (target * fc).sum() < 0
    return (returning ? "goHome" : "explore") + (opposite ? " reversal" : " lateral")
      + (turn == 0 ? "" : " + yaw")
  }

  // Independently constructed worlds. Only one limiting face is close. All
  // other faces lie at least 10 m away. Dither around the *specified* radius,
  // without calling the implementation under test to place any walls.
  var distance: Double {
    let past = age + 0.085
    let exposure = past + 0.70
    let sigma = 3 * visualError + 0.03
    let growth = sigma * past + (0.45 + sigma) * (exposure + 2.0/3)
    let r = 3 * positionError + growth + exposure * 0.60 + 0.20
    switch limit {
    case .outline, .exclusion: return sqrt(2) * (r + hypot(0.14, 0.14) + 0.08) + offset
    case .ceiling, .heightLimit: return r + 0.14 + offset
    default: return r + 0.47 + offset
    }
  }

  func fly(_ base: Fixture) -> FlightGuardCore.Decision {
    var room = TransitionRoom()
    var f = base
    var draft: Mission?
    let d = distance
    switch limit {
    case .wall: room.high.x = d
    case .unknown: room.low.z = -d
    case .roof: room.high.y = d
    case .floor: room.low.y = -d
    case .ceiling: room.ceiling = d
    case .heightLimit: draft = testDraft(height: d)
    case .outline: draft = testDraft(rectangle(x: -10...d))
    case .exclusion: draft = testDraft(avoid: [rectangle("avoid", z: -9 ... -d)])
    }
    if let draft {
      f = Fixture(core: testCore(transitionProfile, draft: draft))
      f.prime()
    }
    f.telemetry.velocity = fc
    f.pose.velocity = visual
    f.pose.velocityError = visualError
    f.pose.error = positionError
    f.wish = .init(phase: returning ? .goHome : .explore, velocity: target, turn: turn)
    return issueTransition(f, room: room, age: age)
  }

  // Independent continuous piecewise-linear plant. Maximal wind, camera
  // error and FC bias act together towards the nearest limit. A second,
  // adversarial response accelerates to the old saturation in any direction.
  // Each segment's endpoints bound every point of its straight sweep. Test
  // the remaining stop cone at BOTH endpoints, including the very last one.
  func simulate(_ sticks: Sticks, hostile: Bool) -> Double {
    let wall = limit.toward
    let airframe = wall.y == 0 ? hypot(0.14, 0.14) : 0.06
    let clearance = distance - airframe - 0.08
    let drift = wall * (0.45 + 3 * visualError + 0.03)
    var p = wall * (3 * positionError + (3 * visualError + 0.03) * (age + 0.085))
    var v = mode == 0 ? fc : visual
    let wanted = Vector(3 * sticks.right, 0.8 * sticks.up, -3 * sticks.forward)
    let delay = age + 0.085 + 0.10
    // At any failure the plant may carry on for another 350 ms, then
    // brake at only 0.9 m/s². The extremal stop is straight at this face.
    let reserve = 0.35 * (0.60 + length(drift))
      + (0.60 / 0.9) * (0.30 + length(drift))
    var worst = (p * wall).sum()
    var failedAt = p
    var failedSpeed = v
    var t = 0.0
    while t < delay + 0.25 {
      let dt = min(0.01, delay + 0.25 - t)
      let input: Vector
      if hostile { input = wall * 0.60 }
      else if t < delay { input = v }
      else if (v * wanted).sum() < 0 { input = .zero }
      else { input = wanted }
      // Slower than the simulated 160 ms velocity response. Brake before
      // reversing, then accelerate towards the new heading.
      let diff = input - v
      if hostile { v = input }
      else if input == .zero { v *= max(0, 1 - 0.9 * dt / max(length(v), 1e-9)) }
      else { v += diff * (dt / 0.22) }
      p += (v + drift) * dt
      worst = max(worst, (p * wall).sum())
      t += dt
      if t <= delay + 0.25 * lossFraction {
        failedAt = p
        failedSpeed = v
      }
    }
    // Separately run an actual camera blackout. Delay the stop while the
    // vehicle still accelerates, then brake from the resulting speed.
    let coast = 0.35
    var loss = 0.0
    while loss < coast {
      let dt = min(0.02, coast - loss)
      failedSpeed += (wanted - failedSpeed) * (dt / 0.22)
      failedAt += (failedSpeed + drift) * dt
      loss += dt
    }
    let brakeTime = length(failedSpeed) / 0.9
    let stopped = failedAt + (0.5 * failedSpeed + drift) * brakeTime
    return min(clearance - worst - reserve, clearance - (stopped * wall).sum(),
      10 - length(p) - reserve - 0.30)
  }
}

private func length(_ v: Vector) -> Double { (v*v).sum().squareRoot() }

@Test func interruptedDirectionChangesStayInsideEveryLimit() throws {
  var base = Fixture(core: testCore(transitionProfile))
  base.prime()
  var rng = Dice()
  var accepted = 0, near = 0, vetoed = 0, nearAccepted = 0
  var counts = [String: Int](), minima = [String: Double](), limits = [String: Int]()
  var closest = [(Double, String)]()
  for i in 0..<160_000 {
    let x = Trial(i, &rng)
    guard x.oldVeto else { continue }
    vetoed += 1
    if abs(x.offset) <= 0.10 {
      near += 1
      limits[x.limit.rawValue, default: 0] += 1
    }
    let result = x.fly(base)
    let permitted = result.sticks != .neutral
    if permitted != (x.offset > 0) {
      Issue.record("trial \(i), \(x), \(result)")
      return
    }
    if !permitted { continue }
    accepted += 1
    if x.offset <= 0.10 { nearAccepted += 1 }
    let margin = min(x.simulate(result.sticks, hostile: false), x.simulate(result.sticks, hostile: true))
    if !(margin > 0) {
      Issue.record("contact or exit at \(i), \(x), margin \(margin)")
      return
    }
    counts[x.kind, default: 0] += 1
    minima[x.kind] = min(minima[x.kind] ?? .infinity, margin)
    if closest.count < 20 || margin < closest.last!.0 {
      let line = "\(i)\t\(x.limit.rawValue)\t\(x.distance)\t\(margin)\t\(x.offset)\t\(x.kind)\t\(x.mode)\t\(x.lossFraction)\t\(x.age)\t\(x.visual)\t\(x.fc)\t\(x.target)\t\(x.turn)\t\(x.positionError)\t\(x.visualError)"
      closest.append((margin, line))
      closest.sort { $0.0 < $1.0 }
      if closest.count > 20 { closest.removeLast() }
    }
  }
  #expect(vetoed >= 150_000 && accepted >= 100_000 && near >= 100_000 && counts.count == 8)
  print("Simulated old veto", vetoed, "newly accepted", accepted, "near", near, "near accepted", nearAccepted)
  print("Near limits", limits)
  for name in counts.keys.sorted() { print(name, counts[name]!, "minimum m", minima[name]!) }
  if let path = ProcessInfo.processInfo.environment["DRONE_CLOSEST"] {
    let header = "trial\tlimit\tdistance_m\tremaining_m\tproof_slack_m\tkind\tmode\tloss_fraction\tage_s\tvisual_mps\tfc_mps\twish_mps\tyaw_radps\tposition_sigma_m\tspeed_sigma_m"
    let table = ([header] + closest.map { $0.1 }).joined(separator: "\n") + "\n"
    try table.write(toFile: path, atomically: true, encoding: .utf8)
  }
}
