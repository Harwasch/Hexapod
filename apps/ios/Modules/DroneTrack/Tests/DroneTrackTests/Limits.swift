import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// Pull away from rest to 1.2 m/s at 10 Hz. No picture is missing and every
// packet arrives on time, but the speed inside it was measured `late`
// seconds before the picture. A receipt time cannot reveal that.
@Test func lateSpeedCannotMoveAFix() async throws {
  for late in [0.055, 0.15, 0.25, 0.35] {
    for acceleration in [2.0, 3.0] {
      for forward in [false, true] {
        try await pull(DroneTracker(), late, acceleration, forward)
      }
    }
  }
}

private func pull(
  _ tracker: isolated DroneTracker, _ late: Double, _ a: Double, _ forward: Bool
) throws {
  let keys = (0..<8).map { Room.view(Room.pose(0.05 * Double($0)), Double($0)) }
  try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  var seed: UInt64 = 5
  var locked = [Int]()
  for n in 0..<24 {
    let time = 1 + Double(n) / 10
    let t = max(0, time - 2)
    let ramp = min(t, 1.2 / a)
    let x = a * ramp * ramp / 2 + 1.2 * (t - ramp)
    let camera = forward ? Room.pose(0, 0.5 - x) : Room.pose(x - 0.5)
    let frame = Noise.add(Room.view(camera, time).picture, &seed)
    let speed = (min(1.2, max(0, t - late) * a) * 10).rounded() / 10
    let packet = Telemetry(
      receivedAt: time - 0.03, flight: .flying, height: 1.3,
      velocity: forward ? [0, 0, -speed] : [speed, 0, 0], attitude: .zero, gimbalPitch: 0,
      sourceOrder: UInt64(n + 1))
    let result = tracker.track(frame, telemetry: packet)
    guard result.usableLock, let body = result.body else { continue }
    locked.append(n)
    let error = distance(body.position - camera.position)
    #expect(
      error <= result.positionBound(age: 0), "late \(late), \(a) m/s2, picture \(n)")
  }
  // The phone scan stays in view. Refusing everything is no answer.
  #expect(locked.contains(10) && locked.contains(23) && locked.count >= 18, "late \(late), \(a)")
}

// The same late packets while the drone turns away from everything the
// phone scanned. Only points it placed itself can still show a pull.
@Test func lateSpeedBeyondTheScan() async throws {
  try await beyond(DroneTracker(), 0.3)
}

private func beyond(_ tracker: isolated DroneTracker, _ late: Double) throws {
  try tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  // 1 m/s2 up to 0.5 m/s forward, then the same back from 5 s on.
  func speed(_ t: Double) -> Double { max(-0.5, min(0.5, max(0, t - 0.5), 5.5 - t)) }
  var travelled = 0.0
  var own = 0
  for i in 0..<100 {
    let t = Double(i) / 10
    let yaw = min(.pi, 0.5 * travelled)
    let camera = Room.pose(0, -travelled, yaw: -yaw)
    let v = speed(t - late)
    let packet = Telemetry(
      receivedAt: t, flight: .flying, height: 1.3, velocity: [-v * sin(yaw), 0, -v * cos(yaw)],
      attitude: [0, yaw + 0.47, 0], gimbalPitch: 0)
    let result = tracker.track(Room.view(camera, t).picture, telemetry: packet)
    for j in 0..<100 { travelled += speed(t + Double(j) / 1000) / 1000 }
    guard result.usableLock, let body = result.body else { continue }
    if tracker.mapStats?.anchored == 0 { own += 1 }
    #expect(
      distance(body.position - camera.position) <= result.positionBound(age: 0), "picture \(i)")
  }
  #expect(own >= 5)
}

enum Noise {
  static func add(_ original: CameraFrame, _ seed: inout UInt64) -> CameraFrame {
    var frame = original
    for i in stride(from: 0, to: frame.luma.count, by: 3) {
      seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
      let n = Int(-3 + 7 * Double(seed >> 33) / Double(1 << 31))
      frame.luma[i] = UInt8(clamping: Int(frame.luma[i]) + n)
    }
    return frame
  }
}
