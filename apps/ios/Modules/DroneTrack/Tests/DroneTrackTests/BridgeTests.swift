import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// Replay the very same picture pair with the second metric measurement
// withheld. Keep natural and injected dropouts in separate rows.
struct BridgeAudit {
  private var rows = "n,case,age,error,bound,ratio\n"
  private var recorded = HoverBridge()
  private var last: Telemetry?
  // Keep each faulty sensor in the same mode on both ends of the
  // exposure pair. Otherwise a stuck-zero stream can never establish
  // an anchor on a moving flight, the most important case to test.
  private var streams = [String: HoverBridge]()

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
      #expect(p.positionBound(age: 0) == .infinity && p.velocity == nil)
      #expect((0.001...0.35).contains(frame.time - p.time) && b <= 1)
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
        var trial = streams[name] ?? HoverBridge()
        sample = info!
        switch name {
        case "wrong": sample.velocity = -v + XYZ(0.04, 0, 0)
        case "stuck": sample.velocity = .zero
        case "delayed": sample.velocity = last?.velocity
        case "quantised": sample.velocity = (v * 10).rounded(.toNearestOrAwayFromZero) / 10
        case "stale": sample.receivedAt = frame.time - 0.16
        default: break
        }
        var missing = trial
        let candidate = missing.update(frame, sample, failure, allowed: true)
        _ = trial.update(frame, sample, fix, allowed: true)
        streams[name] = trial
        if name == "stale" { #expect(candidate == nil) }
        check(candidate, name)
      }
    }
    last = info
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
    for speed in [Double.nan, .infinity, 0.11] {
      var corrupt = bridge
      var info = sample(i)
      info.velocity = [speed, 0, 0]
      #expect(corrupt.update(view, info, loss, allowed: true) == nil)
    }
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
