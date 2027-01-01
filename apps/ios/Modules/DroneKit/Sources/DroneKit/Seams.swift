import Foundation

// What the tracker, the explorer, the guard and the screens hand each other. Same frames as
// Drone.swift, except cameras: a camera pose is x right, y up, z back, so it looks along -Z.
// Depth is metres along the optical axis. Every time is the phone's monotonic clock.

/// One decoded picture, already corrected for the lens. Row-major, no padding.
public struct CameraFrame: Sendable, Equatable {
  public var time: Double
  public var width, height: Int
  public var luma: [UInt8]
  /// Interleaved RGB, when a caller needs colour. Tracking uses luma only.
  public var rgb: [UInt8]?
  public var lens: Lens
  public init(time: Double, width: Int, height: Int, luma: [UInt8], rgb: [UInt8]? = nil, lens: Lens) {
    (self.time, self.width, self.height) = (time, width, height)
    (self.luma, self.rgb, self.lens) = (luma, rgb, lens)
  }
}

/// Independent positive evidence (e.g. parallax), never inferred from sky or a missing return.
/// Same layout and optical-axis metres as depth. Zero means no evidence.
public struct ClearRanges: Sendable, Equatable {
  public var metres, confidence: [Float]
  public init(metres: [Float], confidence: [Float]) {
    (self.metres, self.confidence) = (metres, confidence)
  }
}

/// Depth seen from one pose. A value that is not finite and above zero is unknown, never clear.
public struct DepthView: Sendable, Equatable {
  public var time: Double
  public var width, height: Int
  public var metres: [Float]
  public var lens: Lens
  public var camera: Pose
  /// One standard deviation as a fraction of depth, by the maker's own honest estimate.
  public var relativeError: Double
  /// Metres of pose uncertainty at capture. Erode clear evidence by this bound in
  /// addition to depth uncertainty. Nil is unstamped, never precise flight evidence.
  public var positionBound: Double?
  /// Largest angle between `camera` and the true rotation when the picture was
  /// taken, as in PoseEstimate.turnLimit. Nil is unstated, never zero.
  public var turnLimit: Double?
  public var clearRanges: ClearRanges?
  /// Optional stereo grid of unconfirmed obstacles, in optical-axis metres.
  /// Zero means absent. These sites supply no distance or clear evidence.
  public var possibleObstacles: [Float]?
  /// Detected utility pole positions in spin x,z. Close corridors between pairs.
  public var poles: [SIMD2<Double>] = []
  /// Fraction of the image with usable tracking features.
  public var texture: Double?
  public init(time: Double, width: Int, height: Int, metres: [Float], lens: Lens, camera: Pose,
    relativeError: Double)
  {
    (self.time, self.width, self.height) = (time, width, height)
    (self.metres, self.lens, self.camera, self.relativeError) = (metres, lens, camera, relativeError)
  }
}

/// The iPhone's LiDAR scan of the place, in the world frame everything else uses.
public struct SpinScan: Sendable {
  public struct Keyframe: Sendable {
    public var picture: CameraFrame
    public var depth: DepthView
    public init(picture: CameraFrame, depth: DepthView) { (self.picture, self.depth) = (picture, depth) }
  }
  public var vertices: [SIMD3<Float>]
  /// Three indices a triangle, counter-clockwise from the side that was seen.
  public var triangles: [UInt32]
  public var keyframes: [Keyframe]
  /// The drone as it stands on the ground.
  public var launch: Pose
  public init(vertices: [SIMD3<Float>], triangles: [UInt32], keyframes: [Keyframe], launch: Pose) {
    (self.vertices, self.triangles) = (vertices, triangles)
    (self.keyframes, self.launch) = (keyframes, launch)
  }
}

/// Where the person said the drone may go.
public struct ScanSpace: Sendable, Equatable, Codable {
  /// Closed outline seen from above, world x and z.
  public var outline: [SIMD2<Double>]
  public var floor, ceiling: Double
  public var throughDoorways: Bool
  public init(outline: [SIMD2<Double>], floor: Double, ceiling: Double, throughDoorways: Bool) {
    (self.outline, self.floor, self.ceiling) = (outline, floor, ceiling)
    self.throughDoorways = throughDoorways
  }
}

/// Where one picture alone places the aircraft, found by a search over the
/// whole phone scan. Nothing of the running position, the motion history or the
/// controller may start, limit or break ties in that search. Nil if a second
/// answer stands, the search did not finish or the picture is not a new one.
public struct PlaceProof: Sendable, Equatable {
  /// World position of the airframe, as in PoseEstimate.body.
  public var position: SIMD3<Double>
  /// Radians. Heading of the airframe, and camera pitch above the horizon.
  public var yaw, pitch: Double
  /// The search's own bounds in metres, not one standard deviation. They leave
  /// out the error of the phone scan itself, which all proofs share.
  public var horizontalLimit, verticalLimit: Double
  /// The one picture it rests on: when it was taken, and its mark.
  public var pictureTime: Double
  public var pictureID: UInt64
  public init(position: SIMD3<Double>, yaw: Double, pitch: Double, horizontalLimit: Double,
    verticalLimit: Double, pictureTime: Double, pictureID: UInt64)
  {
    (self.position, self.yaw, self.pitch) = (position, yaw, pitch)
    (self.horizontalLimit, self.verticalLimit) = (horizontalLimit, verticalLimit)
    (self.pictureTime, self.pictureID) = (pictureTime, pictureID)
  }
}

public struct PoseEstimate: Sendable, Equatable {
  public enum State: String, Sendable, Codable { case searching, locked, weak, lost }
  public enum Source: String, Sendable, Codable { case camera, gps }
  /// GPS means speed and height aided navigation without a visual lock.
  public var source: Source
  /// When the underlying fix or picture arrived, never a prediction or delivery time.
  public var time: Double
  public var state: State
  /// The airframe, body to world. Nil unless locked or weak.
  public var body: Pose?
  public var camera: Pose?
  /// World axes, metres per second.
  public var velocity: SIMD3<Double>?
  /// One standard deviation of speed, m/s. GPS requires an explicit estimate.
  public var velocityError: Double
  /// One standard deviation of position, metres.
  public var error: Double
  /// 0...1. Speed scales with it; it must fall before the pose goes wrong, not after.
  public var confidence: Double
  /// Largest angle in radians between the stated rotation and the true one when
  /// the picture was taken. A bound about any axis, not one standard deviation.
  /// It moves a surface at range r sideways by up to r x sin(turnLimit). Add
  /// the turning rate times the picture delay and age for the rotation of now.
  /// It is measured against the phone scan and leaves out the scan's own bend.
  /// Infinite, so unstated, without landmarks of the phone scan.
  public var turnLimit = Double.infinity
  /// The newest finished place proof, older than this fix. Nil for a real
  /// aircraft until a bench proof for it exists.
  public var place: PlaceProof?
  /// Structural quality only. Never grants movement without motionLimit and a swept proof.
  public var usableLock: Bool {
    guard state == .locked, confidence > 0.5, confidence <= 1, error.isFinite, error >= 0,
      velocityError.isFinite, velocityError >= 0, time >= 0,
      time.isFinite, let body else { return false }
    if let v = velocity {
      guard v.x.isFinite, v.y.isFinite, v.z.isFinite else { return false }
    } else if source == .gps { return false }
    let p = body.position, q = body.rotation
    return p.x.isFinite && p.y.isFinite && p.z.isFinite && abs((q * q).sum() - 1) <= 1e-5
  }
  public init(time: Double, state: State, body: Pose? = nil, camera: Pose? = nil,
    velocity: SIMD3<Double>? = nil, error: Double = .infinity, confidence: Double = 0,
    source: Source = .camera, velocityError: Double? = nil)
  {
    self.source = source
    self.velocityError = velocityError ?? (source == .camera ? 0.05 : .infinity)
    (self.time, self.state, self.body, self.camera) = (time, state, body, camera)
    (self.velocity, self.error, self.confidence) = (velocity, error, confidence)
  }
}

public extension PoseEstimate {
  /// Three-sigma radial bound in metres, including drift over the age of the fix.
  func positionBound(age: Double) -> Double {
    guard usableLock, (0...0.5).contains(age) else { return .infinity }
    // A GPS fix alone cannot certify sub-metre precision near a surface. Keep
    // at least 1.5 m of radial allowance even for an overconfident receiver.
    let sigma = max(source == .gps ? 0.5 : 0.01, error)
    return 3 * sigma + driftBound * age
  }

  // Even a reported zero variance cannot eliminate growth between observations.
  private var driftBound: Double { 3 * max(0.01, velocityError) }

  /// Radius to prove in addition to the body, safety and directional margins.
  /// Reserve velocity uncertainty and residual wind throughout reaction and braking.
  func sweepBound(age: Double, speed: Double, braking: Double, wind: Double) -> Double {
    guard speed.isFinite, speed >= 0, braking.isFinite, braking > 0,
      wind.isFinite, wind >= 0 else { return .infinity }
    let bound = positionBound(age: age)
    guard bound.isFinite else { return .infinity }
    return bound + wind * age + (driftBound + wind) * (0.35 + age + speed / braking)
  }

  /// Maximum m/s for a proved sweep. Clearance is the least extra radius beyond
  /// the nominal body and safety margin along the WHOLE path. Travel is its length.
  /// Reserve 250 ms to neutral + 100 ms delivery, then brake. Drift in any direction
  /// consumes radius through the end of braking. Zero means no translation.
  func motionLimit(age: Double, clearance: Double, travel: Double,
    braking: Double, cap: Double, wind: Double) -> Double
  {
    let bound = positionBound(age: age)
    guard bound.isFinite, clearance.isFinite, clearance >= bound, travel.isFinite, travel > 0,
      braking.isFinite, braking > 0, cap.isFinite, cap > 0, wind.isFinite, wind >= 0 else { return 0 }
    let reaction = 0.35 + age
    let drift = driftBound + wind
    let radial = braking * ((clearance - bound - wind * age) / drift - reaction)
    let a = braking * reaction
    let stop = sqrt(a * a + 2 * braking * travel) - a
    guard radial.isFinite, stop.isFinite else { return 0 }
    func fits(_ v: Double) -> Bool {
      reaction * v + v * v / (2 * braking) <= travel
        && sweepBound(age: age, speed: v, braking: braking, wind: wind) <= clearance
    }
    let candidate = cap * confidence
    if fits(candidate) { return candidate }
    // Inversion can round outward. Re-evaluate both inequalities in the forward
    // direction. If cancellation is severe, keep the last proved lower speed.
    var hi = max(0, min(candidate, stop, radial))
    if fits(hi) { return hi }
    var lo = 0.0
    for _ in 0..<24 {
      let mid = lo + (hi - lo) / 2
      if fits(mid) { lo = mid } else { hi = mid }
    }
    return lo
  }
}

/// GPS transit requires a continuous proof over previously mapped air. Unknown or
/// occupied cells count alike. Clearance of the grown body must never decrease
/// anywhere on the segment. Evidence must predate visual loss and include its
/// capture positionBound. A map without this proof cannot support GPS movement.
public protocol CoarseFlightSpace: FreeSpace {
  func preservesClearance(from start: SIMD3<Double>, to end: SIMD3<Double>,
    halfExtents: SIMD3<Double>, provedBy time: Double) -> Bool
}

public protocol DroneTracking: Sendable {
  func begin(scan: SpinScan, profile: DroneProfile) async throws
  func track(_ frame: CameraFrame, telemetry: Telemetry?) async -> PoseEstimate
  /// The newest depth good enough for the map, or nil. Each is returned once.
  func takeDepth() async -> DepthView?
}

/// Clear means the entire shaft was seen empty down to flat support across the footprint.
/// Height is world Y and seenAt is the oldest observation supporting the answer.
public enum LandingShaft: Sendable, Equatable {
  case unknown, blocked, clear(surfaceHeight: Double, seenAt: Double)
}

public struct GroundEstimate: Sendable, Equatable {
  public let height, slope, error, seenAt: Double
  /// World Y and vertical error in metres, slope in radians.
  public init(height: Double, slope: Double, error: Double, seenAt: Double) {
    (self.height, self.slope, self.error, self.seenAt) = (height, slope, error, seenAt)
  }
}

public extension FreeSpace {
  func ground(at point: SIMD2<Double>) -> GroundEstimate? { nil }
  func speedLimit(at position: SIMD3<Double>, along direction: SIMD3<Double>) -> Double { 0.5 }
  func landingShaft(at position: SIMD3<Double>, halfExtents: SIMD3<Double>) -> LandingShaft { .unknown }
  func nearestLandingSpot(from position: SIMD3<Double>, halfExtents: SIMD3<Double>) -> SIMD3<Double>? { nil }
  var ceiling: Double? { nil }
}

/// Only space that has been seen empty counts. Unknown, solid and outside the limits are all closed.
public protocol FreeSpace: Sendable {
  func ground(at point: SIMD2<Double>) -> GroundEstimate?
  /// Additional local cap in m/s. Guard still checks its entire stopping sweep.
  func speedLimit(at position: SIMD3<Double>, along direction: SIMD3<Double>) -> Double
  func landingShaft(at position: SIMD3<Double>, halfExtents: SIMD3<Double>) -> LandingShaft
  /// Nearest candidate airframe centre at current height. Guard independently checks travel and shaft.
  func nearestLandingSpot(from position: SIMD3<Double>, halfExtents: SIMD3<Double>) -> SIMD3<Double>?
  /// World Y of the independent flight limit.
  var ceiling: Double? { get }
  /// Metres the airframe's box can travel from `start` along the unit `direction`, up to `limit`.
  /// Zero when it does not fit where it is.
  func freeTravel(from start: SIMD3<Double>, along direction: SIMD3<Double>,
    halfExtents: SIMD3<Double>, limit: Double) -> Double
}

/// What the explorer wants. The guard decides what the aircraft gets.
public struct FlightWish: Sendable, Equatable {
  public enum Phase: String, Sendable, Codable { case hover, turn, explore, goHome, land, done }
  public var phase: Phase
  /// World axes, metres per second.
  public var velocity: SIMD3<Double>
  /// Radians per second, clockwise seen from above.
  public var turn: Double
  public var gimbalPitch: Double?
  public init(phase: Phase, velocity: SIMD3<Double> = .zero, turn: Double = 0,
    gimbalPitch: Double? = nil)
  {
    (self.phase, self.velocity, self.turn, self.gimbalPitch) = (phase, velocity, turn, gimbalPitch)
  }
}

public struct ScanProgress: Sendable, Equatable, Codable {
  /// Share of the reachable surface found so far that is seen from two angles, 0...1.
  public var coverage: Double
  public var secondsLeft: Double?
  /// World points still to fly, nearest first.
  public var path: [SIMD3<Double>]
  public init(coverage: Double = 0, secondsLeft: Double? = nil, path: [SIMD3<Double>] = []) {
    (self.coverage, self.secondsLeft, self.path) = (coverage, secondsLeft, path)
  }
}

public enum ReturnBudget: Sendable, Equatable {
  case noKnownWayHome, seconds(Double)
}

public extension DroneExploring {
  func configure(mission: Mission, aircraftCeiling: Double, legalCeiling: Double) async throws {
    throw DroneFailure.unsupported
  }
  func returnBudget() async -> ReturnBudget { .noKnownWayHome }
}

public protocol DroneExploring: Sendable {
  /// Before begin, and again after confirmed edits. All ceilings are absolute world Y.
  func configure(mission: Mission, aircraftCeiling: Double, legalCeiling: Double) async throws
  func returnBudget() async -> ReturnBudget
  /// `resume` is what `saved()` gave when the last battery ended.
  func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) async throws
  func observe(_ depth: DepthView) async
  func wish(pose: PoseEstimate, telemetry: Telemetry, now: Double) async -> FlightWish
  func freeSpace() async -> any FreeSpace
  func progress() async -> ScanProgress
  func saved() async throws -> Data
}
