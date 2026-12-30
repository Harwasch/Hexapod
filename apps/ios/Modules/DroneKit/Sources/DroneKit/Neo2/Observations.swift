import Foundation

/// Only motion reports produce samples. An unrelated push must never refresh a stale flight state.
struct Observations {
  private var battery: Double?
  private var batteryTime = -Double.infinity
  private var critical = false
  private var cameraTime = -Double.infinity
  private var recording: Bool?
  private var mode: UInt8?
  func movieMode(_ now: Double) -> Bool { mode == 1 && (0...1).contains(now - cameraTime) }
  private var pitchTime = -Double.infinity
  private var pitch: Double?
  private var lastMotion = -Double.infinity
  private(set) var ring: Data?
  private(set) var latest: Telemetry?

  mutating func receive(_ p: DUML, at now: Double) -> Telemetry? {
    guard now.isFinite, now >= 0, [0, 32, 64].contains(p.flags) else { return nil }
    let b = p.body
    switch (p.from, p.set, p.id) {
    case (3, 3, 0x55):
      guard [2, 14].contains(p.to), now >= batteryTime, b.count == 10 else { return nil }
      batteryTime = now
      battery = b[8] <= 100 ? Double(b[8]) : nil
      critical = b[0] & 0x28 != 0
    case (1, 2, 0x80):
      guard [2, 28].contains(p.to), b.count == 60, now >= cameraTime else { return nil }
      cameraTime = now
      mode = b[4]
      let state = b[0] >> 6
      recording = state == 2 ? true : state == 0 ? false : nil
    case (4, 4, 5):
      guard b.count == 50, now >= pitchTime else { return nil }
      pitchTime = now
      pitch = abs(b.signed(0)) <= 1800 ? b.signed(0) * .pi / 1800 : nil
    case (_, 0x24, 8):
      guard (10...728).contains(b.count), b.count == 8 + 2 * Int(b.word(6)) else { return nil }
      ring = Data(b) // Archive raw units only. Never populate Telemetry.proximity from this.
    case (3, 3, 0x43):
      guard [2, 14, 0xaa].contains(p.to), b.count == 85, now > lastMotion else { return nil }
      lastMotion = now
      let flags = b[32] & 14
      let motors = flags & 8 != 0
      let height = b.signed(16) / 10
      let mode = b[30] & 127
      let angles = SIMD3(b.signed(24), b.signed(28), b.signed(26)) * (Double.pi / 1800)
      let yaw = angles.y
      // SDK GroundToUAV rotation. Axis assignment assumes forward/right/down, to be bench checked.
      let x = b.signed(18) / 10, y = b.signed(20) / 10
      let velocity = SIMD3(cos(yaw) * y - sin(yaw) * x, -b.signed(22) / 10,
        -cos(yaw) * x - sin(yaw) * y)
      let flight: Telemetry.Flight
      if motors && mode == 12 { flight = .landing }
      else if angles.max() > .pi || angles.min() < -.pi || velocity.max() > 30 || velocity.min() < -30 {
        flight = .unknown
      } else if flags == 12 { flight = .flying }
      else if flags == 8 { flight = .takingOff }
      else if flags == 0 && abs(height) <= 0.1 && (velocity * velocity).sum() <= 0.01 {
        flight = .grounded
      } else { flight = .unknown }
      let powerFresh = (0...3).contains(now - batteryTime)
      // Mode 12 is sufficient. The reported reason byte is diagnostic, never an override.
      let sample = Telemetry(receivedAt: now, flight: flight, motorsOn: motors,
        batteryPercent: powerFresh ? battery : nil, batteryCritical: critical,
        height: height, velocity: velocity, attitude: angles,
        gimbalPitch: (0...0.5).contains(now - pitchTime) ? pitch : nil,
        recording: (0...1).contains(now - cameraTime) ? recording : nil,
        landingReason: flight == .landing ? "FC \(b[37])" : nil)
      latest = sample
      return sample
    default: break
    }
    return nil
  }

  func fresh(_ now: Double) -> Telemetry? {
    guard let latest, (0...0.5).contains(now - latest.receivedAt) else { return nil }
    return latest
  }
}
