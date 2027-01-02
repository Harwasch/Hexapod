import DroneKit
import DroneSimulated
import Foundation

// A prescribed request, never a bypass of the guard. The actual manoeuvre
// must be present at its midpoint before the aircraft sees any new air.
final class DoorWind {
  struct Spec: Codable {
    let phase: String
    let speed, rise: Double
    let seed: UInt64
  }
  struct Trigger: Encodable {
    let phase: String
    let time: Double
    let rate: SIMD3<Double>
    let turn: Double
  }
  let spec: Spec
  var triggered: Trigger?
  private var firstFlight: Int?
  private var heading: Double?
  private(set) var start = false
  private(set) var stop = false

  static func selected(seed: UInt64) throws -> DoorWind? {
    guard let text = ProcessInfo.processInfo.environment["SORTIE_DOOR_WIND"] else { return nil }
    #if SORTIE_DOOR_WIND
      let s = try JSONDecoder().decode(Spec.self, from: Data(text.utf8))
      guard s.seed == seed, [1, 4].contains(seed), [6, 9, 12].contains(s.speed),
        [0, 0.5, 2].contains(s.rise),
        ["hover", "climb", "step10", "step20", "step30", "turn", "descent", "landing"].contains(s.phase),
        Trial.value("wind") == 0, Trial.int("gusts") == 0
      else { throw DroneFailure.refused("Invalid door wind") }
      return DoorWind(s)
    #else
      throw DroneFailure.refused("Requires pinned door wind simulator")
    #endif
  }
  private init(_ spec: Spec) { self.spec = spec }

  func request(_ i: Int, _ s: SimulationState, launch: Double?) -> FlightWish {
    start = false
    let v = s.truth.velocity
    let yaw = s.truth.body.headingInMap
    let turn = heading.map { atan2(sin(yaw - $0), cos(yaw - $0)) * 20 } ?? 0
    heading = yaw
    if s.flight == .flying && firstFlight == nil { firstFlight = i }
    let n = i - (firstFlight ?? i)
    stop = n == 100 && s.flight == .flying
    let active = s.flight == .flying && (40..<80).contains(n)
    var wish = FlightWish(phase: .hover)
    var qualify = false
    switch spec.phase {
    case "climb": qualify = s.flight == .takingOff && s.now - (launch ?? s.now) >= 0.5 && v.y > 0
    case "landing": qualify = s.flight == .landing
    case "hover": qualify = n == 30 && s.flight == .flying && v.norm < 0.05
    case "turn":
      if active { wish = FlightWish(phase: .turn, turn: 0.4) }
      qualify = active && n == 60 && abs(turn) > 0.1
    case "descent":
      if active { wish = FlightWish(phase: .explore, velocity: [0, -0.15, 0]) }
      qualify = active && n == 60 && v.y < -0.1
    default:
      let step = Double(spec.phase.suffix(2))! / 100
      if active { wish = FlightWish(phase: .explore, velocity: [0, 0, -step]) }
      qualify = active && n == 60 && abs(v.z + step) <= 0.2 * step
    }
    if triggered == nil && qualify {
      triggered = Trigger(phase: spec.phase, time: s.now, rate: v, turn: turn)
      start = true
    }
    return wish
  }
}
