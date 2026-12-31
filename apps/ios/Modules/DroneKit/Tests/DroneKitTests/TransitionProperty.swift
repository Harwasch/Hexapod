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
  var vetoed = 0
  for i in 0..<160_000 {
    let x = Trial(i, &rng)
    guard x.oldVeto else { continue }
    vetoed += 1
    let decision = x.fly(base)
    if decision.sticks != .neutral {
      Issue.record("old veto bypassed at \(i), \(x), \(decision)")
      return
    }
  }
  #expect(vetoed >= 150_000)
  print("Simulated old direction vetoes retained", vetoed)
}

/// Independent face-normal integration of a tangential doorway crossing.
/// The jamb extends through the complete passage. For horizontal faces we
/// turn towards it at the worst allowed heading. For vertical faces all
/// drift acts up (or down). Other faces are at least ten metres away.
private struct Passage {
  let face: Limit
  let age, sigma, position, rate, error, requested, yaw, jitter: Double
  let mode: Int
  let along: Vector

  init(_ i: Int, _ dice: inout Dice) {
    face = Limit.allCases[i % 8]
    mode = Int(dice.next() * 5)
    age = dice.next() * 0.24
    sigma = 0.01 + 0.08 * dice.next()
    position = 0.03 + 0.10 * dice.next()
    rate = mode < 2 ? dice.next() * 0.029 : 0.04 + dice.next() * 0.33
    error = mode < 2 ? rate : (mode == 2 ? 0.029 : mode == 3 ? 0.015 : 0)
    requested = 0.05 + dice.next() * 0.45
    yaw = dice.next() * 0.1
    jitter = dice.next() * 0.12 - 0.035
    along = face.toward.z == 0 ? [0,0,-1] : [1,0,0]
  }

  var distance: Double {
    let obstacle = face == .wall || face == .unknown || face == .floor || face == .roof
    let growth = (3 * sigma + 0.45 + (obstacle ? 0.12 : 0)) * (age + 0.35 + rate / 1.2)
    let lateral = (rate * (0.35 + age) + rate * rate / 2.4) * sin(0.15 + 0.1 * (0.35 + age))
    let base = position + growth + 0.08
    switch face {
    case .outline, .exclusion: return max(0.79, sqrt(2) * (base + 0.115 + lateral) + jitter)
    case .wall, .unknown: return base + 0.115 + lateral + jitter
    case .heightLimit: return max(0.89, base + 0.058 + jitter)
    default: return base + 0.058 + jitter
    }
  }

  func issue(_ base: Fixture, distance d: Double, opening: Bool = false) -> FlightGuardCore.Decision {
    var f = base
    var room = TransitionRoom(opening: opening)
    var draft: Mission?
    switch face {
    case .wall: room.high.x = d
    case .unknown: room.low.z = -d
    case .floor: room.low.y = -d
    case .roof: room.high.y = d
    case .ceiling: room.ceiling = d
    case .heightLimit: draft = testDraft(height: d)
    case .outline: draft = testDraft(rectangle(x: -10...d))
    case .exclusion: draft = testDraft(avoid: [rectangle("avoid", z: -9 ... -d)])
    }
    if let draft {
      f = Fixture(core: testCore(neoProfile, draft: draft))
      f.pose.velocity = .zero
      f.pose.velocityError = 0.01
      // Moving the limiting face inward by 10 cm may close the launch
      // itself. Require that refusal rather than simulating a flight the
      // guard never authorised.
      let flying = f.telemetry
      f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false,
        batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
      f.pose.body?.position.y = -1
      _ = f.step(0)
      _ = f.step(0.25)
      let launch = f.step(0.3, .takeOff)
      if launch.action != .takeOff {
        #expect(launch.reason == .blocked && launch.sticks == .neutral)
        return launch
      }
      f.telemetry = flying
      f.pose.body?.position.y = 0
      f.offset = 1
    }
    f.pose.velocity = along * (mode == 0 ? 0 : rate)
    f.telemetry.velocity = along * (mode == 0 ? rate : rate - error)
    f.pose.velocityError = sigma
    f.pose.error = position / 3
    f.wish = .init(phase: mode == 4 ? .goHome : .explore, velocity: along * requested, turn: yaw)
    return issueTransition(f, room: room, age: age)
  }

  func remaining(_ sticks: Sticks) -> (atBrake: Double, atEnd: Double) {
    let wanted = hypot(3 * sticks.right, 3 * sticks.forward)
    let nearSurface = face == .wall || face == .unknown || face == .floor || face == .roof
    let wash = nearSurface ? 0.12 : 0.0
    let horizontal = face.toward.y == 0
    let radius = hypot(0.0905, 0.0885)
    let body = horizontal ? hypot(radius, 0.032) : 0.032 + radius * sin(0.2)
    let projection = horizontal ? sin(0.15 + yaw * (age + 0.63)) : 0
    // Three independent starts of the full draft, including a completely
    // calm approach and a sudden step halfway through the door. Use a
    // 220 ms speed response and 0.9 m/s² brakes. Errors act with the wind.
    var closest = distance, final = distance
    for onset in [0.0, age + 0.10, age + 0.225] {
      // The pose is stamped at receipt. Start the earliest disturbance
      // at exposure. The vehicle cannot coast through 85 ms for free.
      var p = position + 0.085 * (wash + (onset == 0 ? 0.45 : 0))
      var v = rate
      var t = 0.0
      let neutral = age + 0.35
      while t < neutral {
        let dt = min(0.01, neutral - t)
        let next = t + dt
        let old = v
        if next > age + 0.10 { v += (wanted - v) * (dt / 0.22) }
        p += (max(v, old) * projection + 3 * sigma + wash) * dt
        p += max(0, next - max(t, onset)) * 0.45
        t = next
      }
      // Record the finite brake checkpoint, then continue applying the
      // residual through the full eight-second attack, including hover.
      let braking = v / 0.9
      p += braking * (v * projection / 2 + 3 * sigma + 0.45 + wash)
      closest = min(closest, distance - p - body)
      p += max(0, 8 - neutral - braking) * (0.45 + wash)
      final = min(final, distance - p - body)
    }
    return (closest, final)
  }
}

@Test func fullDraftHalfwayThroughPassage() {
  // Preserve the original 480k prefix. The wider reversal reserve
  // reduces permissions, so extend the sample to retain 100k of them.
  passageStress(count: 800_000, full: true)
}

@Test func sustainedPassageSmoke() {
  passageStress(count: 1_600, full: false)
}

private func passageStress(count: Int, full: Bool) {
  var base = Fixture(core: testCore(neoProfile))
  base.prime()
  var dice = Dice(state: 0xA7_2026)
  var allowed = 0, near = 0, nearAllowed = 0
  var closest = Double.infinity
  var failures = 0, forcedContacts = 0, doorwayPermissions = 0
  var counts = [Int](repeating: 0, count: 5)
  // Keep the original failing corpus as a prefix. Extend it so that the
  // stricter stop still exercises at least 100,000 actual permissions.
  for i in 0..<count {
    if i == 160_000 {
      print("Original passage corpus", i, "accepted", allowed, "near", near, "contacts", failures)
    }
    let x = Passage(i, &dice)
    // Identical inputs in two environments. First an opening, then
    // an isolated limit with no identified door. The latter is also
    // a forced-exposure control for the unbounded-residual counterexample.
    let door = x.issue(base, distance: x.distance, opening: true)
    if door.sticks != .neutral { doorwayPermissions += 1 }
    let result = x.issue(base, distance: x.distance)
    let moving = result.sticks != .neutral
    // A real flip in the decision within 10 cm, not proximity to a guessed threshold.
    let other = x.issue(base, distance: x.distance + (moving ? -0.10 : 0.10))
    if (other.sticks == .neutral) == moving {
      near += 1
      if moving { nearAllowed += 1 }
    }
    guard moving else { continue }
    allowed += 1
    counts[x.mode] += 1
    let (left, end) = x.remaining(result.sticks)
    if !(end > 0) { forcedContacts += 1 }
    closest = min(closest, left)
    if !(left > 0) {
      if failures == 0 { Issue.record("contact at \(i), \(x), \(result), \(left)") }
      failures += 1
    }
  }
  print("Simulated passages", count, "door permissions", doorwayPermissions, "isolated limits accepted",
    allowed, "near", near, "near accepted", nearAllowed, "min at brake", closest,
    "contacts by brake", failures, "contacts by 8 s under continuous residual", forcedContacts, "modes", counts)
  #expect(doorwayPermissions == 0 && failures == 0)
  #expect(allowed > 0)
  if full { #expect(allowed >= 100_000 && near >= 100_000 && counts.min()! > 10000) }
}
