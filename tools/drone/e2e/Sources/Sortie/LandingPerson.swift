import DroneKit
import DroneSimulated
import Foundation

/// One local observer per flight. Only the tap, never the simulated geometry,
/// crosses into FlightGuard. Times use the aircraft clock.
final class LandingPerson {
  struct Event: Encodable {
    let kind: String
    let time: Double
    let place: SIMD3<Double>
    var clear: Bool?
    var id: Int?
    var reason: String?
    var pressed: Double?
  }

  private struct Question {
    var id: Int
    var since: Double
    let seen, truth: SIMD3<Double>
    var lastFit: Double
    var due: Double
    var pressed: Double?
    var gap: String?
  }

  let policy: String
  private let delay: Double
  private var asked: Question?
  private var serial = 0
  private var quiet = -Double.infinity
  private var used = false
  private(set) var events = [Event]()

  init(_ policy: String) throws {
    self.policy = policy
    switch policy {
    case "none": delay = .infinity
    case "no": delay = 0.5
    default:
      guard policy.hasPrefix("yes:"), let seconds = Double(policy.dropFirst(4)),
        seconds.isFinite, seconds >= 0
      else { throw DroneFailure.refused("Invalid landing answer") }
      delay = max(0.5, seconds)
    }
  }

  // Use the simulator's launch square (0.5 m each side of centre).
  // Box zero bounds the floor. People, furniture and vehicles are all
  // ordinary obstacles, including anything partway down the shaft.
  static func clear(_ world: SimulatedWorld, at p: SIMD3<Double>) -> Bool {
    let h = SimulatedWorld.profile.halfExtents
    let r = max(0.5, hypot(h.x, h.z))
    let foot = SIMD3(p.x, world.groundHeight(x: p.x) + h.y, p.z)
    guard let floor = world.boxes.first, p.y.isFinite, p.y >= foot.y,
      p.x - r >= floor.low.x, p.x + r <= floor.high.x,
      p.z - r >= floor.low.z, p.z + r <= floor.high.z
    else { return false }
    return !world.boxes.dropFirst().contains {
      $0.intersects(from: p, to: foot, halfExtents: [r, h.y, r])
    }
  }

  private func withdraw(_ reason: String, at now: Double, truth: SIMD3<Double>) {
    guard let q = asked else { return }
    events.append(
      Event(
        kind: "withdraw", time: now, place: truth, id: q.id, reason: reason,
        pressed: q.pressed))
    asked = nil
  }

  // lastFit dates the picture, not the watchdog tick replaying it. A gap
  // can hide the landing wish too: PhoneOrder temporarily substitutes hover.
  func look(
    now: Double, place: SIMD3<Double>?, truth: SIMD3<Double>, world: SimulatedWorld,
    picture: Double? = nil, wanted: Bool = true, ready: Bool = true, stopped: Bool = false
  ) -> Bool {
    guard !used, now.isFinite else { return false }
    if stopped {
      withdraw("stop", at: now, truth: truth)
      return false
    }
    let stamp = picture ?? now
    let fix: SIMD3<Double>? = place.flatMap { p in
      (0...0.5).contains(now - stamp) && stamp >= 0 && p.indices.allSatisfy { p[$0].isFinite }
        ? p : nil
    }
    func near(_ a: SIMD3<Double>, _ b: SIMD3<Double>) -> Bool {
      hypot(a.x - b.x, a.z - b.z) <= 0.3
    }
    if let q = asked {
      if !near(q.truth, truth) || fix.map({ !near(q.seen, $0) }) == true {
        withdraw("move", at: now, truth: truth)
      } else if now > q.lastFit + 1 {
        withdraw(q.gap ?? "gap", at: now, truth: truth)
      }
    }
    guard var q = asked else {
      guard wanted, ready, let fix, now >= quiet else { return false }
      serial += 1
      asked = Question(
        id: serial, since: now, seen: fix, truth: truth, lastFit: stamp,
        due: now + delay)
      events.append(Event(kind: "ask", time: now, place: truth, id: serial))
      return false
    }
    let fits = wanted && fix != nil && stamp >= q.lastFit
    if fits {
      q.lastFit = stamp
      q.gap = nil
    } else if q.gap == nil {
      q.gap = fix == nil || stamp < q.lastFit ? "position gap" : "wish gap"
    }
    if let press = q.pressed, now > press + 1 {
      events.append(Event(kind: "expired", time: now, place: truth, id: q.id, pressed: press))
      q.pressed = nil
      q.due = now + delay
    }
    // Renew the ID, not the words or the original place. A held tap
    // belongs only to the ID that was current when the finger went down.
    if fits, ready, q.pressed == nil, now > q.since + 10 {
      serial += 1
      q.id = serial
      q.since = now
      events.append(Event(kind: "renew", time: now, place: truth, id: serial))
    }
    if q.pressed == nil, now >= q.due, now <= q.since + 10, ready || !fits {
      let clear = Self.clear(world, at: truth)
      if policy == "no" || !clear {
        events.append(
          Event(kind: "no", time: now, place: truth, clear: clear, id: q.id, pressed: now))
        asked = nil
        quiet = now + 5
        return false
      }
      q.pressed = now
    }
    asked = q
    guard fits, ready, let press = q.pressed else { return false }
    // Someone can walk underneath while the tap waits for a fix.
    used = Self.clear(world, at: truth)
    events.append(
      Event(
        kind: used ? "yes" : "no", time: now, place: truth, clear: used,
        id: q.id, pressed: press))
    asked = nil
    quiet = now + 5
    return used
  }

  func update(
    _ input: inout GuardInputs, wish: FlightWish, state: SimulationState, applied: Bool,
    launched: Bool
  ) {
    let p = state.truth.body.position
    if launched && state.flight == .grounded && events.last?.kind != "touchdown" {
      withdraw("touchdown", at: state.now, truth: p)
      events.append(Event(kind: "touchdown", time: state.now, place: p))
    }
    guard !used, applied, launched else { return }
    guard state.flight == .flying else {
      withdraw("flight ended", at: state.now, truth: p)
      return
    }
    let wanted =
      (wish.phase == .land || wish.phase == .done) && input.command == .none
      && input.telemetry.flight == .flying
      && (0...0.5).contains(input.now - input.telemetry.receivedAt)
    guard wanted || asked != nil else { return }
    // Watch the existing question through a brief guard recovery, but
    // only start or release on the original stationary refusal.
    let d = input.replay(wish)
    // be0738b54 also sets landing during a recoverable stale hold.
    // That flag alone does not mean the aircraft was told to descend.
    let stopped = input.command == .stop || d.reason == .stopped
    if !stopped && (d.action != .none || (d.landing && d.reason != .stale)) {
      withdraw("guard landing", at: state.now, truth: p)
      return
    }
    let ready =
      d.reason == .explorer && d.sticks == .neutral
      && d.helpReason == .landingSiteUnverified
    if look(
      now: state.now, place: input.pose.usableLock ? input.pose.body?.position : nil,
      truth: p, world: state.truth.world, picture: input.pose.time, wanted: wanted, ready: ready,
      stopped: stopped)
    {
      input.command = .landHere
    }
  }
}
