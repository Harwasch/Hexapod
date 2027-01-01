import DroneKit
import DroneSimulated
import Foundation
import Testing

@Test func draughtBelowHalfASpeedStepCanDisappear() throws {
  // Bound the biased input to the actual receiver. Even with +5% scale,
  // +2.5 cm/s slow bias and +1.5 cm/s noise, 0.5 cm/s rounds to zero.
  // At 3 cm/s some flights cross the threshold and others stay silent.
  var silent = 0
  var detected = 0
  for seed: UInt64 in 1...64 {
    var readings = AircraftReadings(seed: seed, scene: .room, mode: .realistic)
    for i in 0..<60 {
      let t = Double(i) / 20
      let speed = i < 20 ? 0.005 : 0.03
      let sample = readings.sample(
        Telemetry(
          receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: 90,
          height: 1.2, velocity: [speed, 0, 0], attitude: .zero, gimbalPitch: 0))
      guard let v = sample.velocity, let packet = readings.packet else { continue }
      #expect(packet.sampledAt < packet.receivedAt && packet.receivedAt <= t)
      if packet.sampledAt < 1 {
        #expect(v == .zero)
      } else if v == .zero {
        silent += 1
      } else {
        #expect(abs(hypot(v.x, v.z) - 0.1) < 1e-10)
        detected += 1
      }
    }
  }
  #expect(silent > 0 && detected > 0)
}
