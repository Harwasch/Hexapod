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

// Virtual time moves on the existing 50 ms guard clock. Compute synchronously
// but withhold the entire quote, skip new map observations while the explorer
// is busy and never queue a second call behind it (Mission.swift 7774b4438c9).
final class PlannerClock {
  struct Event: Codable {
    let tick: Int
    let stamp: Double
    let wallNS, delayNS: UInt64
    var status: String
    var resolved: Int?
  }
  struct Record: Codable {
    var positionWarning = PositionNotice.warning
    let factor: Int
    var events: [Event] = []
  }
  private var record: Record
  private let replay: Record?
  private let plant: UInt64?
  private var pending: (PhoneOrder, Double)?
  var busy: Bool { pending != nil }
  var charging: Bool { record.factor != 0 || plant != nil || (replay?.events.first?.delayNS ?? 0) > 0 }
  private(set) var feedback: Double?

  init() throws {
    let env = ProcessInfo.processInfo.environment
    guard let factor = Int(env["SORTIE_PLANNER_FACTOR"] ?? "0"), [0, 1, 2, 4].contains(factor)
    else { throw DroneFailure.refused("Planner factor") }
    record = Record(factor: factor)
    plant = env["SORTIE_PLANNER_PLANT"].flatMap(UInt64.init)
    if let path = env["SORTIE_PLANNER_REPLAY"] {
      let old = try JSONDecoder().decode(Record.self, from: Data(contentsOf: URL(fileURLWithPath: path)))
      guard old.factor == factor, plant == nil else { throw DroneFailure.refused("Mixed planner replay") }
      replay = old
    } else { replay = nil }
  }

  func answer(_ order: inout PhoneOrder, previous: PhoneOrder, start: UInt64, tick: Int,
              pose: PoseEstimate, telemetry: Telemetry) throws {
    let wall = DispatchTime.now().uptimeNanoseconds - start
    let n = record.events.count
    var delay = wall * UInt64(record.factor)
    if let replay {
      guard replay.events.indices.contains(n), replay.events[n].tick == tick,
        replay.events[n].stamp == pose.time else { throw DroneFailure.refused("Planner replay diverged at tick \(tick)") }
      delay = replay.events[n].delayNS
    } else if let plant, n == 0 { delay = plant }
    record.events.append(Event(tick: tick, stamp: pose.time, wallNS: wall, delayNS: delay,
      status: delay == 0 ? "used" : "pending"))
    if delay == 0 { feedback = order.appAt; return }
    pending = (order, telemetry.receivedAt)
    order = previous
    order.hold(now: pending!.0.appAt)
  }

  func poll(_ tick: Int, now: Double, latest: PoseEstimate, newFrame: Bool, order: inout PhoneOrder) {
    feedback = nil
    guard let (candidate, packet) = pending else { return }
    let n = record.events.count - 1
    let event = record.events[n]
    let elapsed = UInt64(tick - event.tick) * 50_000_000
    if event.delayNS > 200_000_000 && elapsed >= 200_000_000 && event.status == "pending" {
      record.events[n].status = "timeout"
      record.events[n].resolved = tick
    }
    guard elapsed >= event.delayNS else { return }
    pending = nil
    guard event.delayNS <= 200_000_000 else { return }
    record.events[n].resolved = tick
    guard !newFrame, latest.usableLock, latest.time == event.stamp,
      (0...0.5).contains(now - latest.time), (0...0.5).contains(now - packet)
    else { record.events[n].status = "superseded"; return }
    order = candidate
    feedback = candidate.appAt
    record.events[n].status = "used"
  }

  func save(_ directory: String) throws {
    if let replay, replay.events.count != record.events.count {
      throw DroneFailure.refused("Unused planner replay events")
    }
    try JSONEncoder().encode(record).write(to: URL(fileURLWithPath: directory + "/planner.json"))
  }
}

extension PhoneOrder {
  mutating func hold(now: Double) {
    appAt = now
    wish = FlightWish(phase: .hover)
    #if SORTIE_ROUTE
      route = nil
    #endif
  }
}
