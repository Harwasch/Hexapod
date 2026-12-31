import DroneKit
import Foundation

// Mirror Mission.Observation's camera/time checks in the Linux harness.
// Only the two historical experiments bypass the phone's per-picture cadence.
enum DeliveryMode: String {
  case legacy, depth, phone
}

enum FlightSample {
  // Snapshot once, 50 ms after exposure. A drain tick has no newer picture.
  static func samplesMotion(picture: Int, tick: Int) -> Bool {
    tick % 2 == 1 && picture == tick / 2
  }
  static func registered(_ pose: PoseEstimate, frame: CameraFrame) -> Bool {
    guard pose.usableLock, pose.time == frame.time, let position = pose.body?.position else {
      return false
    }
    return position.indices.allSatisfy { abs(position[$0]) < 10000 }
  }
  static func registeredDepth(_ view: DepthView?, pose: PoseEstimate, frame: CameraFrame)
    -> DepthView?
  {
    // Mirror DroneTrack.preciseCameraLock across revisions predating that API.
    // Keep broad navigation fixes in the error audit, never as camera evidence.
    guard var d = view, registered(pose, frame: frame),
      pose.source == .camera, pose.positionBound(age: 0) < 0.30,
      let camera = pose.camera, d.camera == camera, d.time == frame.time, d.lens == frame.lens,
      (1...4096).contains(d.width), (1...4096).contains(d.height),
      d.metres.count == d.width * d.height, (0...1).contains(d.relativeError),
      (0.01...100).contains(d.lens.fx), (0.01...100).contains(d.lens.fy),
      (0...1).contains(d.lens.cx), (0...1).contains(d.lens.cy),
      camera.position.indices.allSatisfy({ abs(camera.position[$0]) < 10000 }),
      (0.999...1.001).contains((camera.rotation * camera.rotation).sum())
    else { return nil }
    let given = d.positionBound ?? 0
    let estimate = pose.positionBound(age: 0)
    guard given.isFinite, given >= 0, estimate.isFinite else { return nil }
    d.positionBound = max(given, estimate)
    return d
  }
}

// Guard runs its watchdog every 50 ms. Only a newly processed picture
// refreshes the app heartbeat, budget, map and explorer request.
struct PhoneOrder {
  var appAt = 0.25
  private var lastFrame = -Double.infinity
  var wish = FlightWish(phase: .hover)
  var space: (any FreeSpace)?
  var budget = ReturnBudget.noKnownWayHome

  // Hold a route only for the fix which priced it. A watchdog tick still
  // checks the very same quote, while the next exposure invalidates it.
  #if SORTIE_ROUTE
    var route: FlightGuardCore.HomeRoute?
  #endif

  @discardableResult
  mutating func update(
    now: Double, pose: PoseEstimate, telemetry: Telemetry, map: any FreeSpace,
    budget: @autoclosure () -> ReturnBudget,
    postWish: Bool = false, ask: () -> FlightWish
  ) -> Bool {
    guard now >= appAt, pose.time > lastFrame, pose.time >= 0, telemetry.receivedAt >= 0,
      (0...0.5).contains(now - pose.time),
      (0...0.5).contains(now - telemetry.receivedAt)
    else { return false }
    lastFrame = pose.time
    appAt = now
    self.space = map
    let asked = pose.usableLock && telemetry.flight == .flying
    // Historical pairs latched the previous quote. Keep the control
    // byte-exact. Joined explorers update their route inside wish().
    if !postWish { self.budget = budget() }
    wish = asked ? ask() : FlightWish(phase: .hover)
    if postWish { self.budget = budget() }
    return asked
  }
}
