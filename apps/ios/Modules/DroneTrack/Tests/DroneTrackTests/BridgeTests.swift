import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// Replay the very same picture pair with the second metric measurement
// withheld. Keep natural and injected dropouts in separate rows.
struct BridgeAudit {
  private var rows = "n,case,age,error,bound,ratio\n"
  private var bridge = HoverBridge()
  private var recorded = HoverBridge()
  private var last: Telemetry?

  mutating func observe(
    _ n: Int, _ frame: CameraFrame, _ info: Telemetry?, _ fix: PoseEstimate,
    _ truth: XYZ, _ depth: DepthView?, original: Bool? = nil
  ) {
    func check(_ p: PoseEstimate?, _ name: String) {
      guard let p, let body = p.body else { return }
      let e = distance(body.position - truth)
      let b = 3 * p.error
      rows += "\(n),\(name),\(frame.time-p.time),\(e),\(b),\(e/b)\n"
      #expect(!p.usableLock && p.state == .weak && p.camera == nil && p.confidence == 0)
      #expect(b.isFinite && e <= b, "Bridge \(name) frame \(n)")
    }
    if let original {
      let masked = original ? fix : PoseEstimate(time: frame.time, state: .lost)
      check(recorded.update(frame, info, masked, allowed: true), "recorded")
    }
    if fix.state == .weak && fix.camera == nil && fix.body != nil {
      check(fix, "actual")
      #expect(depth == nil)
    }
    if var sample = info, let v = sample.velocity {
      let failure = PoseEstimate(time: frame.time, state: .lost)
      for name in ["nominal", "wrong", "stuck", "delayed", "quantised", "stale"] {
        var trial = bridge
        sample = info!
        switch name {
        case "wrong": sample.velocity = -v + XYZ(0.04, 0, 0)
        case "stuck": sample.velocity = .zero
        case "delayed": sample.velocity = last?.velocity
        case "quantised": sample.velocity = (v * 10).rounded(.toNearestOrAwayFromZero) / 10
        case "stale": sample.receivedAt = frame.time - 0.16
        default: break
        }
        let candidate = trial.update(frame, sample, failure, allowed: true)
        if name == "stale" { #expect(candidate == nil) }
        check(candidate, name)
      }
    }
    last = info
    _ = bridge.update(frame, info, fix, allowed: true)
  }

  func write(_ path: String) throws {
    try rows.write(toFile: path + ".bridges", atomically: true, encoding: .utf8)
  }
}

@Test func hoverExpires() throws {
  let pose = Room.pose()
  var bridge = HoverBridge()
  func sample(_ i: Int) -> Telemetry {
    Telemetry(
      receivedAt: Double(i) / 10, flight: .flying, velocity: .zero,
      attitude: [0, Double(i) * 0.04, 0], gimbalPitch: 0, sourceOrder: UInt64(i))
  }
  let key = Room.view(pose, 0).picture
  let fix = PoseEstimate(
    time: 0, state: .locked, body: pose, camera: pose, error: 0.02, confidence: 0.9)
  _ = bridge.update(key, sample(0), fix, allowed: true)
  let loss = PoseEstimate(time: 0.1, state: .lost)
  var old = key
  for i in 1...4 {
    let view = Room.view(Room.pose(yaw: -0.04 * Double(i)), Double(i) / 10).picture
    var frozen = bridge
    old.time = view.time
    #expect(frozen.update(old, sample(i), loss, allowed: true) == nil)
    var reordered = bridge
    var info = sample(i)
    info.sourceOrder = 0
    #expect(reordered.update(view, info, loss, allowed: true) == nil)
    let p = bridge.update(view, sample(i), loss, allowed: true)
    if i <= 2 {
      let weak = try #require(p)
      #expect(weak.body == pose && weak.time == 0 && weak.camera == nil && !weak.usableLock)
      #expect(3 * weak.error >= 0.06 + 2 * view.time)
    }
    if i == 4 { #expect(p == nil) }
    old = view
  }
}
