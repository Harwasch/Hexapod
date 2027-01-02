@testable import DroneKit
import Foundation

/// Simulated place proofs. No tracker supplies one yet. Made from the true
/// place, never from the running position: one search at a time, finished
/// `lag` after its picture, with a bias all of them share and some jitter.
struct PlaceSimulator {
  enum Lie { case none, wrong, jump, twin, repeated, stops, late, wide }
  var lie = Lie.none, every = 1.0, lag = 1.0, bias = SIMD3(0.015, 0, -0.01), from = 20.0
  /// The camera's tilt follows the guard.
  var pitch = 0.0
  /// No search finishes in this time.
  var quiet: ClosedRange<Double>?
  /// What each proof states, sideways and up.
  var limit = 0.05
  private var packet = (time: -1.0, pitch: 0.0)
  /// One telemetry packet never changes its tilt.
  mutating func reported(_ packetTime: Double) -> Double {
    if packetTime != packet.time { packet = (packetTime, pitch) }
    return packet.pitch
  }
  private var due = 0.0, mark: UInt64 = 0, done: PlaceProof?, next: (at: Double, proof: PlaceProof)?, seed: UInt64 = 11

  init(_ lie: Lie = .none, seed: UInt64 = 11) { (self.lie, self.seed) = (lie, seed) }
  private mutating func jitter() -> Double {
    seed = seed &* 6364136223846793005 &+ 1442695040888963407
    return 2 * Double(seed >> 11) * 0x1p-53 - 1
  }
  mutating func tilt(_ goal: Double?, _ dt: Double) {
    guard let goal else { return }
    pitch += max(-dt, min(dt, goal - pitch))
  }
  /// Picture is the guard's time of a picture that showed p and yaw.
  mutating func step(_ now: Double, picture: Double, at p: SIMD3<Double>, yaw: Double) -> PlaceProof? {
    if let ready = next, now >= ready.at { (done, next) = (ready.proof, nil) }
    if next == nil, now >= due, !(lie == .stops && now > from), quiet?.contains(now) != true {
      due = now + every
      mark += 1
      var place = p + bias + SIMD3(jitter(), jitter(), jitter()) * 0.01
      if lie == .wrong, now > from { place.x += 0.3 }
      if lie == .jump, now > from, mark % 5 == 0 { place.x -= 0.4 }
      if lie == .twin, now > from { place.x += 4 }
      let limit = lie == .wide ? 0.2 : self.limit
      var proof = PlaceProof(position: place, yaw: yaw + 0.01 * jitter(), pitch: pitch + 0.01 * jitter(),
        horizontalLimit: limit, verticalLimit: limit, pictureTime: picture, pictureID: mark)
      if lie == .repeated, let done, now > from {
        // The same old picture under a new time.
        proof = done
        proof.pictureTime = picture
      }
      next = (now + (lie == .late ? 4 : lag), proof)
    }
    return done
  }
}
