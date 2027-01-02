import Foundation

/// DUML sequence controls source order. Receipt time controls age, even after SWUDP gap repair.
struct Observations {
  static let countsPerUnit = 10.0
  static let linearStep = 1 / countsPerUnit
  static let angleStep = Double.pi / 1800
  private var battery: Double?
  private var batteryTime = -Double.infinity
  private var critical = false
  private var cameraTime = -Double.infinity
  private var recording: Bool?
  private var mode: UInt8?
  func movieMode(_ now: Double) -> Bool { mode == 1 && (0...1).contains(now - cameraTime) }
  private var pitchTime = -Double.infinity
  private var pitch: Double?
  private var sequences: [UInt8: UInt16] = [:]
  private var demanded = false
  private var confirmation: Double?
  private(set) var order: UInt64
  init(order: UInt64 = 0) { self.order = order }

  private mutating func admit(_ p: DUML) -> Bool {
    if let last = sequences[p.id], !(1..<0x8000).contains(p.seq &- last) { return false }
    sequences[p.id] = p.seq
    return true
  }
  private(set) var ring: Data?
  private(set) var latest: Telemetry?

  mutating func receive(_ p: DUML, at now: Double) -> Telemetry? {
    guard now.isFinite, now >= 0, [0, 32, 64].contains(p.flags) else { return nil }
    let b = p.body
    switch (p.from, p.set, p.id) {
    case (3, 3, 0x53):
      // UAV158 landing-confirmation getter, FC03/53, bit 5 of the first LE word.
      guard [2, 14].contains(p.to), b.count == 4, admit(p) else { return nil }
      confirmation = b.word(0) & 0x20 != 0 ? now : nil
      demanded = demanded || confirmation != nil
      latest?.confirmationRequestedAt = confirmation
      latest?.landingDemanded = demanded
      return latest
    case (3, 3, 0x55):
      guard [2, 14].contains(p.to), b.count == 10 else { return nil }
      critical = critical || b[0] & 0x28 != 0
      if admit(p) {
        batteryTime = now
        let level = b[8] <= 100 ? Double(b[8]) : nil
        // A higher percentage cannot extend the endurance of a connected battery.
        battery = level.map { min(battery ?? 100, $0) }
      } else if !critical { return nil }
      latest?.batteryPercent = battery
      latest?.batteryCritical = critical
      if let latest { return latest }
      if critical { return Telemetry(receivedAt: now, flight: .unknown, batteryCritical: true) }
    case (1, 2, 0x80):
      guard [2, 28].contains(p.to), b.count == 60, now >= cameraTime else { return nil }
      cameraTime = now
      mode = b[4]
      let state = b[0] >> 6
      recording = state == 2 ? true : state == 0 ? false : nil
    case (4, 4, 5):
      guard b.count == 50, now >= pitchTime else { return nil }
      pitchTime = now
      pitch = abs(b.signed(0)) <= 1800 ? b.signed(0) * Self.angleStep : nil
    case (_, 0x24, 8):
      guard (10...728).contains(b.count), b.count == 8 + 2 * Int(b.word(6)) else { return nil }
      ring = Data(b) // Archive raw units only. Never populate Telemetry.proximity from this.
    case (3, 3, 0x43):
      guard [2, 14, 0xaa].contains(p.to), b.count == 85 else { return nil }
      let requiresLanding = b[30] & 127 == 12 && b[32] & 8 != 0
      demanded = demanded || requiresLanding
      guard admit(p) else {
        // A conflict may revoke authority but never refresh height, velocity or ground evidence.
        guard requiresLanding else { return nil }
        latest?.landingDemanded = true
        latest?.flight = .landing
        return latest
      }
      order += 1
      let flags = b[32] & 14
      let motors = flags & 8 != 0
      let height = b.signed(16) / Self.countsPerUnit
      let mode = b[30] & 127
      let angles = SIMD3(b.signed(24), b.signed(28), b.signed(26)) * Self.angleStep
      let yaw = angles.y
      // SDK GroundToUAV rotation. Axis assignment assumes forward/right/down, to be bench checked.
      let x = b.signed(18) / Self.countsPerUnit, y = b.signed(20) / Self.countsPerUnit
      let velocity = SIMD3(cos(yaw) * y - sin(yaw) * x, -b.signed(22) / Self.countsPerUnit,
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
        landingReason: flight == .landing ? "FC \(b[37])" : nil, sourceOrder: order, landingDemanded: demanded,
        confirmationRequestedAt: confirmation)
      latest = sample
      return sample
    default: break
    }
    return nil
  }

  func fresh(_ now: Double) -> Telemetry? {
    guard var latest, (0...0.5).contains(now - latest.receivedAt) else { return nil }
    if !(0...3).contains(now - batteryTime) { latest.batteryPercent = nil }
    return latest
  }
}
