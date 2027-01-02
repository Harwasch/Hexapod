import COptics
import DroneSimulated
import Foundation
@testable import DroneExplore
@testable import DroneKit

// Only the Linux comparison executable instantiates this. A missing mode
// must preserve every ordinary sensor, decision and serialized field.
enum Ceiling: String {
  case map, pose, both = "map,pose", all, tour, distance, mappose
  case stated = "distance-stated", tight = "distance-tight", holes = "distance-holes"
  static let warning = "CEILING, not a result"
  var depth: Bool { [.map, .both, .all, .tour].contains(self) }
  var fix: Bool { [.pose, .both, .all, .tour].contains(self) }
  var standIn: Bool { self == .all || self == .tour }
  var label: String { Self.warning + " · " + rawValue + (self == .tight ? " · UNSAFE" : "")
    + (UpperPlace.setting.map { " · UPPER LIMIT · proofs " + $0 + " s" } ?? "") }

  static func selected() throws -> Self? {
    let env = ProcessInfo.processInfo.environment
    guard let value = env["SORTIE_CEILING"] else { return nil }
    #if SORTIE_CEILING
      guard env["SORTIE_DIRECTION"] == "1", let arm = Self(rawValue: value) else {
        throw DroneFailure.refused("Invalid simulation ceiling")
      }
      return arm
    #else
      throw DroneFailure.refused("Ceiling requires the comparison target")
    #endif
  }

  // The scorer starts every occlusion ray here. An embedded cell cannot
  // score from any camera, irrespective of the number of batteries.
  static func sealed(_ plan: Footprint, world: SimulatedWorld) -> Int {
    plan.buckets.values.reduce(0) { count, cells in
      count + cells.filter { cell in
        let p = cell.p + cell.n * 0.00001
        return world.boxes.dropFirst().contains { $0.intersects(from: p, to: p) }
      }.count
    }
  }

  /// Position is the truth with 1 cm. The speed is the one at exposure, so it
  /// is off by whatever it changed by on the way here. State that as 3 sigma.
  static func estimate(_ e: Exposure, time: Double, arriving now: P) -> PoseEstimate {
    PoseEstimate(time: time, state: .locked, body: e.body, camera: e.camera,
      velocity: e.velocity, error: 0.01, confidence: 1,
      velocityError: max(0.01, (now - e.velocity).norm / 3))
  }

  /// What the map receives when only one input is ideal. The ordinary view
  /// still goes to the ground check, and every pose stays the tracker's.
  func mapped(_ view: DepthView?, ideal: DepthView?, pose: PoseEstimate,
    exposure: Exposure, frame: CameraFrame) -> DepthView?
  {
    switch self {
    case .distance:
      guard var d = ideal, let camera = pose.camera else { return nil }
      d.time = frame.time
      d.camera = camera
      d.positionBound = nil  // registeredDepth states the tracker's own limit
      return FlightSample.registeredDepth(d, pose: pose, frame: frame)
    case .stated, .tight, .holes:
      // Only registered observations. Keep the stereo grid, occlusion warnings,
      // texture, pose bound and timing, even when the distances come from truth.
      guard var d = view else { return nil }
      if self == .tight {
        d.relativeError = 0  // UNSAFE: A1's exact optical Z error on noisy stereo.
        return d
      }
      // Sample at these rays, never round to a nearby 480 x 270 pixel.
      let truth = exposure.world.depth(
        camera: exposure.camera, lens: d.lens, width: d.width, height: d.height,
        time: exposure.time)
      for i in d.metres.indices {
        let present = d.metres[i].isFinite && d.metres[i] > 0
        if present == (self == .stated) { d.metres[i] = truth.metres[i] }
      }
      return d
    case .mappose:
      var d = view
      d?.camera = exposure.camera
      d?.positionBound = 0.01
      return d
    default: return view
    }
  }

  static func motion(_ t: Telemetry, at e: Exposure) -> Telemetry {
    var t = t
    let yaw = e.body.headingInMap
    // A packet sampled before lift-off can arrive after it. On the ground its
    // true speed was zero, and the guard refuses a grounded packet that moves.
    let v = t.flight == .grounded ? .zero : e.velocity
    t.velocity = P(cos(yaw)*v.x + sin(yaw)*v.z, v.y, -sin(yaw)*v.x + cos(yaw)*v.z)
    t.height = e.body.position.y - e.world.launch.position.y
    t.attitude = [0, yaw, 0]
    t.gimbalPitch = asin(max(-1, min(1, e.camera.worldRate([0, 0, -1]).y)))
    return t
  }
}

/// One packet has one content. The guard refuses a reading that changes under
/// an unchanged stamp, so replace each packet once, when it arrives.
struct CeilingMotion {
  private var packet, shown: Telemetry?

  mutating func replace(_ t: Telemetry, at e: Exposure) -> Telemetry {
    if t != packet {
      packet = t
      shown = Ceiling.motion(t, at: e)
    }
    return shown!
  }
}

final class CeilingRays {
  // Factories and ranches can start outside the home tile. Keep global
  // voxel keys and move the same 128³ ray window with the camera there.
  private let moving: Bool
  private var priorClear = Set<Key>()
  private var origin = Key(0, 0, 0)
  init(moving: Bool = false) { self.moving = moving }
  private var grid = [UInt8](repeating: 0, count: 128 * 128 * 128)
  private var edits = [Int32](repeating: 0, count: 262144)
  private(set) var hits = Set<Key>()
  private(set) var pixels = 0

  func integrate(_ d: DepthView) throws -> [Key] {
    guard d.width == 480, d.height == 270, d.metres.count == d.width * d.height,
      d.relativeError == 0, d.positionBound == 0, d.lens == SimulatedWorld.lens
    else { throw DroneFailure.refused("Expected full camera depth") }
    let q = d.camera, lens = d.lens
    let dx = q.worldRate([1,0,0]) / (Double(d.width) * lens.fx)
    let dy = q.worldRate([0,-1,0]) / (Double(d.height) * lens.fy)
    let start = q.worldRate([0,0,-1]) + dx * (0.5 - Double(d.width) * lens.cx)
      + dy * (0.5 - Double(d.height) * lens.cy)
    if moving {
      let next = Key(q.position)
      if next != origin {
        grid = [UInt8](repeating: 0, count: grid.count)
        origin = next
      }
    }
    let offset = P(Double(origin.x), Double(origin.y), Double(origin.z)) * Key.size
    let basis = [q.position - offset, start, dx, dy].flatMap { v in
      [v.x / Key.size, v.y / Key.size, v.z / Key.size]
    }
    let capacity = Int32(edits.count)
    let count = ceilingRays(d.metres, Int32(d.width), Int32(d.height), basis, &grid, &edits, capacity)
    guard count >= 0 else { throw DroneFailure.refused("Dense map overflow") }
    pixels += d.metres.count
    var clear = [Key]()
    for i in edits.prefix(Int(count)) {
      let key = origin + Key((i >> 14) - 64, ((i >> 7) & 127) - 64, (i & 127) - 64)
      if grid[Int(i)] == 2 {
        hits.insert(key)
      } else if !moving || (!hits.contains(key) && priorClear.insert(key).inserted) {
        clear.append(key)
      }
    }
    return clear
  }
}

// The stand-in tests the physical hull in the pinned, level home plant.
struct TrueGuard {
  typealias Decision = FlightGuardCore.Decision
  let world: SimulatedWorld
  var profile: DroneProfile { SimulatedWorld.profile }
  var hull: P { profile.halfExtents + 0.08 }

  func cuts(_ a: P, _ b: P, support: Bool = false) -> Bool {
    if !support && min(a.y,b.y) <= hull.y { return true }
    return world.boxes.dropFirst().contains {
      $0.intersects(from: a, to: b, halfExtents: hull)
    }
  }

  func stopping(_ p: P, _ v: P) -> P {
    p + v * (0.35 + v.norm / (2 * profile.fullStick!.braking!))
  }

  func decide(_ wish: FlightWish, at e: Exposure, flight: Telemetry.Flight,
    launch: Bool, depleted: Bool = false) -> Decision {
    let p = e.body.position
    let rates = profile.fullStick!
    switch flight {
    case .grounded:
      guard launch else { return Decision(reason: .grounded) }
      let end = p + P(0, rates.takeOffExcursion!, 0)
      return cuts(p, end, support: true) ? Decision(reason: .blocked)
        : Decision(reason: .takingOff, action: .takeOff)
    case .takingOff: return Decision(reason: .takingOff)
    case .landing: return Decision(reason: .landed, landing: true)
    default: break
    }
    if depleted || wish.phase == .land || wish.phase == .done {
      let floor = P(p.x, profile.halfExtents.y, p.z)
      if cuts(p, floor, support: true) { return Decision(reason: .blocked) }
      return Decision(reason: depleted ? .battery : .explorer, action: .land, landing: true)
    }
    let yaw = e.body.headingInMap
    var v = wish.velocity
    let r = cos(yaw)*v.x + sin(yaw)*v.z
    let f = sin(yaw)*v.x - cos(yaw)*v.z
    let scale = max(1, v.norm / profile.speedCap, abs(r)/rates.right,
      abs(f)/rates.forward, abs(v.y)/rates.up)
    v /= scale
    let pitch = wish.gimbalPitch.map { min(profile.gimbalRange.upperBound, max(profile.gimbalRange.lowerBound, $0)) }
    if v.norm > 0 && (cuts(p, stopping(p,v)) || cuts(p, stopping(p,e.velocity))) {
      return Decision(reason: .blocked, gimbalPitch: pitch)
    }
    let sticks = Sticks(right: r / (rates.right * scale), up: v.y / rates.up,
      forward: f / (rates.forward * scale), turn: min(1, max(-1, wish.turn / rates.turn)))
    return Decision(reason: .explorer, sticks: sticks, gimbalPitch: pitch)
  }
}

// One independent measurement per chosen exposure. We don't modify the
// guard's witness history, decide which pictures agree or repay any charge.
final class UpperPlace: Encodable {
  static let setting = ProcessInfo.processInfo.environment["SORTIE_PROOF"]
  let label = "UPPER LIMIT"
  let interval: Double
  let limit = 0.10  // metres per axis group, PlaceWitness.widest at 81e0b7f2a
  var offered = [Double]()
  var confirmed: [Double]? = []

  private init(_ interval: Double) { self.interval = interval }

  static func selected(_ arm: Ceiling?) throws -> UpperPlace? {
    guard let setting else { return nil }
    #if SORTIE_PLACE_PROOF
      if arm == .both || arm == .pose, let interval = Double(setting),
        [0, 4, 8, 16].contains(interval) { return UpperPlace(interval) }
    #endif
    throw DroneFailure.refused("UPPER LIMIT requires a compatible ideal pose arm")
  }

  func offer(_ pose: inout PoseEstimate, exposure e: Exposure, n: Int) {
    #if SORTIE_PLACE_PROOF
      if let previous = offered.last, pose.time - previous + 1e-9 < interval { return }
      let pitch = asin(max(-1, min(1, e.camera.worldRate([0, 0, -1]).y)))
      pose.place = PlaceProof(position: e.body.position, yaw: e.body.headingInMap,
        pitch: pitch, horizontalLimit: limit, verticalLimit: limit,
        pictureTime: pose.time, pictureID: UInt64(n + 1))
      offered.append(pose.time)
    #endif
  }

  func observe(_ core: FlightGuardCore) {
    guard let time = Mirror(reflecting: core).descendant("places", "confirmedAt") as? Double else {
      confirmed = nil
      return
    }
    if time.isFinite, confirmed?.last != time { confirmed?.append(time) }
  }
}
