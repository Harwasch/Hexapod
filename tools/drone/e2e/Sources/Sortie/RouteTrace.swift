import DroneKit
import Foundation

@testable import DroneExplore

/// Optional observation log for replaying a failed route search. Outputs
/// only. The controller never consults these files or a reconstructed map.
final class RouteTrace {
  struct Reading: Codable {
    let i, index: Int
    let time: Double
    let camera: Pose
    let width, height: Int
    let lens: Lens
    let relativeError: Double
    let bound: Double?
    let metres: [Float]
    let possible, ranges, confidence: [Float]?
    init(_ view: DepthView, tick: Int, index: Int) {
      i = tick
      self.index = index
      time = view.time
      camera = view.camera
      width = view.width
      height = view.height
      lens = view.lens
      relativeError = view.relativeError
      bound = view.positionBound
      metres = view.metres
      // Older tracker/guard pairs have no tentative obstacle field.
      possible = Mirror(reflecting: view).descendant("possibleObstacles", "some") as? [Float]
      ranges = view.clearRanges?.metres
      confidence = view.clearRanges?.confidence
    }
  }

  struct Leg: Encodable {
    let from, to, half: P
    let endpoint, clear: Bool
    let travel: Double
    let closed, below: [Key]
    init(_ a: P, _ b: P, _ h: P, map: Volume) {
      from = a
      to = b
      half = h
      endpoint = map.fits(b, h)
      clear = map.clear(a, b, h)
      let d = (b - a).norm
      travel = d > 0 ? map.freeTravel(from: a, along: (b - a) / d, halfExtents: h, limit: d) : 0
      var cells = [Key]()
      var under = [Key]()
      // clear checks the destination first. If only the sweep fails, inspect
      // the first unproved prism, excluding columns we are allowed to leave.
      let swept = endpoint && !clear && d >= 1e-7 && travel < d
      let u = swept ? (b - a) / d : P.zero
      let left = swept ? a + u * travel : b
      let right = swept ? a + u * min(d, travel + Key.size / 2) : b
      let lo = Key(P(min(left.x, right.x), min(left.y, right.y), min(left.z, right.z)) - h)
      let hi = Key(P(max(left.x, right.x), max(left.y, right.y), max(left.z, right.z)) + h)
      let start = Key(a - h)
      let end = Key(a + h)
      for x in lo.x...hi.x {
        for z in lo.z...hi.z {
          let k = Key(x, 0, z)
          let bottom = map.obstacleStart(k, bottom: Key(P(0, map.space.floor, 0)).y + 2)
          let leaving = swept && (start.x...end.x).contains(x) && (start.z...end.z).contains(z)
          if !leaving && bottom < lo.y {
            for y in bottom..<lo.y where map.state(Key(x, y, z)) == .solid {
              under.append(Key(x, y, z))
            }
          }
          for y in lo.y...hi.y where !map.open(Key(x, y, z), lifting: false) {
            cells.append(Key(x, y, z))
          }
        }
      }
      closed = cells
      below = under
    }
  }

  struct Search: Encodable {
    let route, path: [Leg]
    let previous: [Leg]?
    let here, direct, column: Leg
    init(
      _ p: P, _ home: P, _ box: P, _ route: [P], _ path: [P], _ map: Volume,
      before: [P] = []
    ) {
      func legs(_ points: [P]) -> [Leg] {
        zip([p] + points, points).map { Leg($0, $1, box, map: map) }
      }
      previous = before.isEmpty || before == route ? nil : legs(before)
      self.route = legs(route)
      self.path = legs(path)
      here = Leg(p, p, box, map: map)
      direct = Leg(p, home, box, map: map)
      column = Leg(p, P(home.x, p.y, home.z), box, map: map)
    }
  }

  struct Step: Encodable {
    let positionWarning = PositionNotice.warning
    let search: Search?
    let i: Int
    let routeHome, path: [P]?
    let home: P?
    let plannedAt, observation, postBudget: Double?
    let body, camera: Pose?
    let sigma, commandPitch: Double?
    let sweeps: [Sweep]?
    let probes: OptionsAudit?
  }

  private let steps, depths: FileHandle
  private let encoder = JSONEncoder()
  private var last = -Double.infinity
  private var prior: FlightGuardCore.Reason?
  private var previousRoute = [P]()

  init?(_ directory: String) throws {
    guard ProcessInfo.processInfo.environment["SORTIE_ROUTE_TRACE"] == "1" else { return nil }
    func create(_ name: String) throws -> FileHandle {
      let path = directory + "/" + name + ".jsonl"
      guard FileManager.default.createFile(atPath: path, contents: nil) else {
        throw DroneFailure.unsupported
      }
      return try FileHandle(forWritingTo: URL(fileURLWithPath: path))
    }
    steps = try create("routes")
    depths = try create("depths")
    encoder.outputFormatting = .sortedKeys
    encoder.nonConformingFloatEncodingStrategy = .convertToString(
      positiveInfinity: "+Inf", negativeInfinity: "-Inf", nan: "NaN")
  }

  private func append(_ row: some Encodable, to stream: FileHandle) throws {
    var data = try encoder.encode(row)
    data.append(10)
    try stream.write(contentsOf: data)
  }

  func begin(_ scan: SpinScan) throws {
    for (j, frame) in scan.keyframes.enumerated() {
      try append(Reading(frame.depth, tick: -1, index: j), to: depths)
    }
  }

  func observe(_ depth: DepthView, at i: Int, index: Int, space: any FreeSpace) throws {
    guard depth.time > last, (space as? Volume)?.observation == depth.time else { return }
    last = depth.time
    try append(Reading(depth, tick: i, index: index), to: depths)
  }

  func record(
    _ i: Int, _ input: GuardInputs, _ wish: FlightWish, _ decision: FlightGuardCore.Decision,
    _ refusal: Refusal?, _ view: Mirror, _ budget: ReturnBudget
  ) throws {
    var options: OptionsAudit?
    if decision.reason == .blocked || String(describing: decision.reason) == "noWayHome",
      prior != decision.reason || i % 100 == 0, let refusal,
      let brake = input.profile.fullStick?.braking, input.pose.usableLock
    {
      options = OptionsAudit(
        input, rates: [refusal.visual, refusal.controller].compactMap { $0 },
        request: wish.velocity, brake: brake, age: refusal.age)
    }
    prior = decision.reason
    var seconds: Double?
    if case .seconds(let value) = budget { seconds = value }
    let route = view.descendant("routeHome") as? [P]
    let path = view.descendant("path") as? [P]
    var search: Search?
    if let map = input.map as? Volume, let p = input.pose.body?.position,
      let home = view.descendant("home") as? P, input.pose.usableLock,
      (0...0.5).contains(input.now - input.pose.time), input.telemetry.flight == .flying
    {
      let h = input.profile.halfExtents
      let r = hypot(h.x, h.z)
      let margin = max(
        0.13 + 2 * input.pose.error,
        0.08 + input.pose.positionBound(age: input.now - input.pose.time))
      if margin < 2 && p.sane && home.sane && map.atlas == nil,
        (route ?? []).allSatisfy({ $0.sane }), (path ?? []).allSatisfy({ $0.sane })
      {
        search = Search(
          p, home, P(r, h.y, r) + margin, route ?? [], path ?? [], map, before: previousRoute)
      }
    }
    if let route, route.allSatisfy({ $0.sane }) { previousRoute = route }
    let row = Step(
      search: search, i: i, routeHome: route, path: path,
      home: view.descendant("home") as? P, plannedAt: view.descendant("lastTime") as? Double,
      observation: (input.map as? Volume)?.observation, postBudget: seconds,
      body: input.pose.body, camera: input.pose.camera, sigma: input.pose.error,
      commandPitch: decision.gimbalPitch, sweeps: refusal?.sweeps, probes: options)
    try append(row, to: steps)
  }
}
