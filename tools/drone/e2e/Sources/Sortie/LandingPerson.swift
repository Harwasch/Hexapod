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
    let clear: Bool?
  }

  let policy: String
  private let delay: Double
  private var asked: (time: Double, seen: SIMD3<Double>, truth: SIMD3<Double>)?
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

  // Match the phone's LandingCheck reach, glance and Wait pause. A continuous
  // prompt may renew on screen. We never queue an old press for delivery.
  func look(now: Double, place: SIMD3<Double>?, truth: SIMD3<Double>, world: SimulatedWorld)
    -> Bool
  {
    guard !used, now.isFinite else { return false }
    func near(_ a: SIMD3<Double>, _ b: SIMD3<Double>) -> Bool {
      hypot(a.x - b.x, a.z - b.z) <= 0.3
    }
    if let q = asked, !(place.map { near(q.seen, $0) } == true && near(q.truth, truth)) {
      events.append(Event(kind: "withdraw", time: now, place: truth, clear: nil))
      asked = nil
    }
    guard let place, now >= quiet else { return false }
    guard let q = asked else {
      asked = (now, place, truth)
      events.append(Event(kind: "ask", time: now, place: truth, clear: nil))
      return false
    }
    guard now >= q.time + delay else { return false }
    let clear = Self.clear(world, at: truth)
    used = clear && policy != "no"
    events.append(Event(kind: used ? "yes" : "no", time: now, place: truth, clear: clear))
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
      events.append(Event(kind: "touchdown", time: state.now, place: p, clear: nil))
    }
    guard !used, applied else { return }
    var place: SIMD3<Double>?
    if launched, state.flight == .flying, input.telemetry.flight == .flying,
      input.command == .none, wish.phase == .land || wish.phase == .done,
      input.pose.usableLock, (0...0.5).contains(input.now - input.pose.time),
      (0...0.5).contains(input.now - input.telemetry.receivedAt)
    {
      // Probe a copy before the single live step. No tap while the guard
      // is still manoeuvring, already descending or refusing for another reason.
      let d = input.replay(wish)
      if d.reason == .explorer, d.action == .none, d.sticks == .neutral,
        !d.landing, d.helpReason == .landingSiteUnverified
      {
        place = input.pose.body?.position
      }
    }
    if look(now: state.now, place: place, truth: p, world: state.truth.world) {
      input.command = .landHere
    }
  }
}
