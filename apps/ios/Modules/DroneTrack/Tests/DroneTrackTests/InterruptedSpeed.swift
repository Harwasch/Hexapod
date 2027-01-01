import DroneKit
import Foundation
import Testing

@testable import DroneTrack

@Test func interruptedSpeed() async throws {
  try await replayGap(DroneTracker())
}

private func replayGap(_ tracker: isolated DroneTracker) throws {
  let key = Room.view(Room.pose(), 0)
  try tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  for i in [0, 1, 2, 3, 6, 7, 8] {
    let t = Double(i) / 10
    let frame = Room.view(Room.pose(0.001 * Double(i)), t).picture
    let packet = Telemetry(receivedAt: t - 0.08, flight: .flying, velocity: .zero)
    let pose = tracker.track(frame, telemetry: packet)
    if i < 3 { continue }
    try #require(pose.usableLock)
    let velocity = try #require(pose.velocity)
    let radius = 3 * pose.velocityError
    if i == 6 {
      // Opposite accelerations ±(-1.5, 1.5, 3) for 100 ms each:
      // zero extra displacement, zero extra speed at the only packet
      // (200 ms) and opposite final speeds around 1 cm/s.
      for dx in [-0.30, 0.30] {
        let error = velocity - SIMD3(0.01 + dx, 0, 0)
        #expect(sqrt((error * error).sum()) <= radius)
      }
      #expect(radius >= 0.48 - 1e-12)
    } else {
      #expect(radius < 0.25)
    }
  }
}

@Test func oppositeMotionEnvelope() {
  // Search antisymmetric motions about the chord. The midpoint speed
  // packet agrees on both paths, and every path has zero net offset.
  // For each half, vary the two quarter accelerations independently
  // and reflect them in time. Include constant acceleration (tight).
  for ms in stride(from: 0, through: 1000, by: 5) {
    let h = Double(ms) / 1000
    let radius = endpointRadius(interval: h, centreOffset: 0)
    var peak = 0.0
    for i in -10...10 {
      for j in -10...10 {
        let a = Double(i) * 0.32
        let b = Double(j) * 0.32
        var v = -(a + b) * h / 4
        var x = 0.0
        for acceleration in [a, b, b, a] {
          x += (v + acceleration * h / 8) * h / 4
          v += acceleration * h / 4
        }
        if abs(x) > 1e-12 {
          Issue.record("Invalid opposite pair")
          return
        }
        peak = max(peak, abs(v))
      }
    }
    #expect(abs(peak - radius) < 1e-12)
  }
  #expect(abs(endpointRadius(interval: 0.1, centreOffset: 0.08) - 0.24) < 1e-12)
}

@Test func receiptJitterCannotHideMissingPictures() {
  let offset = SIMD3(0.03, 0.04, 0.0)
  for ticks in 1...10 {
    let dt = Double(ticks) / 10
    for skew in [-0.03, 0, 0.03] {
      let r = motionRadius(dt + skew, .zero, offset, simulated: true)
      #expect(abs(r - (1.6 * dt + 0.05)) < 1e-12)
    }
  }
  // With no cadence guarantee, the exposure interval can be shorter
  // or longer than the time between receipts. Check both extremes.
  for dx in [0.0, 0.08] {
    let r = motionRadius(0.2, SIMD3(dx, 0, 0), .zero, simulated: false)
    for ms in 115...285 {
      let h = Double(ms) / 1000
      #expect(dx / h + 1.6 * h <= r + 1e-12)
    }
  }
}
