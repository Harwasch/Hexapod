import DroneKit
import DroneSimulated
import DroneTrack
import Foundation

extension Telemetry {
  // This revision of Telemetry has no geodetic fields. Keep a timestamped
  // companion to the motion packet, decoded by C's public GPS ingress.
  struct Satellite: Codable, Equatable {
    let time: Double
    let latitude, longitude, altitude: Double?
    let horizontalError, verticalError, obstruction: Double

    var measurement: GPSMeasurement? {
      guard let latitude, let longitude, let altitude else { return nil }
      return GPSMeasurement(
        time: time, latitude: latitude, longitude: longitude, altitude: altitude,
        horizontalError: horizontalError, verticalError: verticalError)
    }
  }

  func satelliteFix(_ packet: Satellite?) -> GPSMeasurement? {
    guard let packet, (0...0.25).contains(packet.time - receivedAt) else { return nil }
    return packet.measurement
  }
}

/// All receiver and survey parameters are simulator assumptions (README).
/// Separate random stream, fixed draws even in outages. No pose feedback.
struct SatelliteReceiver {
  let tie: GlobeTie
  let noise: MotionNoise
  private var state: UInt64
  private var bias = P.zero
  private var jitter = P.zero
  private var last = -Double.infinity
  private var outage = false

  init(_ world: SimulatedWorld) throws {
    state = world.seed ^ 0xe753_817c_4b2f_2639
    // Keep C's Outdoor.swift synthetic surveyed anchor and motion assumptions.
    guard
      let origin = GPSMeasurement(
        time: 0, latitude: 43, longitude: -115, altitude: 500, horizontalError: 0.1,
        verticalError: 0.2),
      let tie = GlobeTie(origin: origin, spinOrigin: .zero, heading: 0.36, headingError: 0.003),
      let noise = MotionNoise(
        speed: 0.03, bias: 0.001, scale: 0.005, height: 0.035, heading: 0.006, yawWalk: 0.0003)
    else { throw DroneFailure.unsupported }
    self.tie = tie
    self.noise = noise
    bias = normal()
    jitter = normal()
  }

  private mutating func uniform() -> Double {
    state &+= 0x9e37_79b9_7f4a_7c15
    var x = state
    x = (x ^ (x >> 30)) &* 0xbf58_476d_1ce4_e5b9
    x = (x ^ (x >> 27)) &* 0x94d0_49bb_1331_11eb
    return (Double((x ^ (x >> 31)) >> 12) + 0.5) / 4_503_599_627_370_496
  }

  private mutating func normal() -> P {
    func draw(_ u: Double, _ v: Double) -> Double {
      sqrt(-2 * log(u)) * cos(2 * .pi * v)
    }
    return P(draw(uniform(), uniform()), draw(uniform(), uniform()), draw(uniform(), uniform()))
  }

  static func obstruction(at p: P, in world: SimulatedWorld) -> Double {
    var factor = 0.0
    for box in world.boxes.dropFirst() where box.finish != .wire {
      // Exclude the ground, low fence and short bushes. Include canopy, roof and walls.
      guard box.high.y - world.groundHeight(x: p.x) > 2 else { continue }
      factor = max(factor, 1 - box.distance(from: p) / 8)
    }
    return factor
  }

  mutating func sample(at p: P, time: Double, world: SimulatedWorld) throws -> Telemetry.Satellite {
    guard p.norm.isFinite, time.isFinite, time >= 0, time > last else {
      throw DroneFailure.refused("Invalid satellite sample")
    }
    let shade = Self.obstruction(at: p, in: world)
    let elapsed = time - last
    last = time
    func advance(_ v: P, _ innovation: P, seconds: Double) -> P {
      let rho = exp(-elapsed / seconds)
      return v * rho + innovation * sqrt(1 - rho * rho)
    }
    bias = advance(bias, normal(), seconds: 45)
    jitter = advance(jitter, normal(), seconds: 1.5)
    let interval = outage ? (1.2 + 3.8 * shade) : (120 / (1 + 14 * shade))
    // No prehistory on acquisition. One transition per scheduled receiver update.
    if uniform() < 1 - exp(-(elapsed.isFinite ? elapsed : 0.2) / interval) {
      outage.toggle()
    }
    let sigma = 1.2 + 3.8 * shade
    let delta = (bias * 0.8 + jitter * 0.6) * P(sigma, sigma * 1.6, sigma)
    let fix = outage ? nil : tie.globe(position: p + delta, time: time, error: sigma)
    guard outage || fix != nil else { throw DroneFailure.refused("Invalid satellite position") }
    return Telemetry.Satellite(
      time: time, latitude: fix?.latitude, longitude: fix?.longitude, altitude: fix?.altitude,
      horizontalError: sigma, verticalError: sigma * 1.6, obstruction: shade)
  }
}
