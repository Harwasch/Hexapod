import Foundation

// The one contract between a drone model and everything above it. Adapters (Neo 2, simulated,
// later official SDKs) conform; the explorer, tracker, guard and screens never name a model.
//
// Frames. World: the spin scan's ARKit world, metres, right-handed, +Y up. Body: x right, y up,
// z back, so the nose is -Z. Angles in radians. Times in seconds on the phone's monotonic clock.

public struct Pose: Sendable, Equatable, Codable {
  public var position: SIMD3<Double>
  /// Unit quaternion x, y, z, w, camera or body to world.
  public var rotation: SIMD4<Double>
  public init(position: SIMD3<Double>, rotation: SIMD4<Double>) {
    self.position = position
    self.rotation = rotation
  }
}

/// Pinhole after the adapter's own lens correction, normalised by image size.
public struct Lens: Sendable, Equatable, Codable {
  public var fx, fy, cx, cy: Double
  /// False until measured on this drone. Uncalibrated lenses may preview, never fly by themselves.
  public var calibrated: Bool
  public init(fx: Double, fy: Double, cx: Double, cy: Double, calibrated: Bool) {
    (self.fx, self.fy, self.cx, self.cy, self.calibrated) = (fx, fy, cx, cy, calibrated)
  }
}

public struct Telemetry: Sendable, Equatable, Codable {
  public enum Flight: String, Sendable, Codable {
    case grounded, takingOff, flying, landing, unknown
  }
  /// Arrival on the phone. A drone's own clock is never mistaken for it.
  public var receivedAt: Double
  /// Increasing motion sample number, unwrapped by the adapter. Never a freshness clock.
  public var sourceOrder: UInt64?
  /// Safety can change without another motion sample. Demands persist through link recovery.
  public var landingDemanded: Bool
  /// Receipt of the aircraft's current confirmation request. Nil outside that state.
  public var confirmationRequestedAt: Double?
  public var flight: Flight
  public var motorsOn: Bool?
  public var batteryPercent: Double?
  /// The aircraft itself asks to land now.
  public var batteryCritical: Bool
  /// Above take-off, metres.
  public var height: Double?
  /// East-north-up is a drone matter: adapters report body axes, metres per second.
  public var velocity: SIMD3<Double>?
  /// Pitch, yaw, roll of the airframe. Yaw is the drone's own heading, not the world's.
  public var attitude: SIMD3<Double>?
  public var gimbalPitch: Double?
  /// Only once units are proven for the model: metres by body bearing. Nil means unknown, never clear.
  public var proximity: [Double?]?
  public var recording: Bool?
  public var landingReason: String?
  public init(receivedAt: Double, flight: Flight, motorsOn: Bool? = nil,
    batteryPercent: Double? = nil, batteryCritical: Bool = false, height: Double? = nil,
    velocity: SIMD3<Double>? = nil, attitude: SIMD3<Double>? = nil, gimbalPitch: Double? = nil,
    proximity: [Double?]? = nil, recording: Bool? = nil, landingReason: String? = nil,
    sourceOrder: UInt64? = nil, landingDemanded: Bool = false, confirmationRequestedAt: Double? = nil)
  {
    self.receivedAt = receivedAt
    self.sourceOrder = sourceOrder
    self.landingDemanded = landingDemanded
    self.confirmationRequestedAt = confirmationRequestedAt
    self.flight = flight
    self.motorsOn = motorsOn
    self.batteryPercent = batteryPercent
    self.batteryCritical = batteryCritical
    self.height = height
    self.velocity = velocity
    self.attitude = attitude
    self.gimbalPitch = gimbalPitch
    self.proximity = proximity
    self.recording = recording
    self.landingReason = landingReason
  }
}

/// Fractions of the model's allowed stick, -1...1 in body axes: right, up, forward, clockwise turn.
public struct Sticks: Sendable, Equatable, Codable {
  public var right, up, forward, turn: Double
  public static let neutral = Sticks(right: 0, up: 0, forward: 0, turn: 0)
  public init(right: Double, up: Double, forward: Double, turn: Double) {
    func unit(_ value: Double) -> Double { value.isFinite ? min(1, max(-1, value)) : 0 }
    self.right = unit(right)
    self.up = unit(up)
    self.forward = unit(forward)
    self.turn = unit(turn)
  }
}

/// One access unit exactly as the aircraft sent it. Decoding is the app's (VideoToolbox) or a test's.
public struct VideoUnit: Sendable, Equatable {
  public enum Codec: String, Sendable { case hevc, h264 }
  public let codec: Codec
  public let receivedAt: Double
  public let keyframe: Bool
  public let annexB: Data
  public init(codec: Codec, receivedAt: Double, keyframe: Bool, annexB: Data) {
    self.codec = codec
    self.receivedAt = receivedAt
    self.keyframe = keyframe
    self.annexB = annexB
  }
}

/// Physical rates in m/s and clockwise rad/s. Never clamp these to actuator fractions.
public struct StickCalibration: Sendable, Equatable, Codable {
  public var right, up, forward, turn: Double
  /// Lower bound on braking (m/s²) and upper bound on automatic climb (m).
  public var braking, takeOffExcursion: Double?
  public init(right: Double, up: Double, forward: Double, turn: Double,
    braking: Double? = nil, takeOffExcursion: Double? = nil)
  {
    (self.right, self.up, self.forward, self.turn) = (right, up, forward, turn)
    (self.braking, self.takeOffExcursion) = (braking, takeOffExcursion)
  }
}

public struct DroneProfile: Sendable, Equatable, Codable {
  public var model: String
  public var simulated: Bool
  /// Installed full width and measured manufacturing tolerance, in metres.
  /// Collision padding is not a scale calibration.
  public var outlineWidth: Double?
  public var outlineTolerance: Double?
  /// Half extents of the airframe with guards, metres.
  public var halfExtents: SIMD3<Double>
  public var lens: Lens
  public var gimbalRange: ClosedRange<Double>
  /// Metres per second and radians per second at full stick, measured, or nil.
  public var fullStick: StickCalibration?
  /// Optical centre relative to airframe centre in body metres.
  public var cameraOffset: SIMD3<Double>
  public var flightSeconds: Double
  // Optional storage keeps previously encoded profiles readable.
  private var configuredSpeed, residualWind: Double?
  // A reconstructed or previously saved profile can omit the simulator's
  // drag coefficient. A positive residual alone requires lasting containment.
  package var rotorDrag: Double?
  var requiresDraughtProof: Bool {
    !simulated || wind > 0 || halfExtents == Self.neo2HalfExtents || rotorDrag != nil
  }
  /// Commanded vector speed in m/s. Real flight cannot opt into simulated rates.
  public var speedCap: Double {
    get {
      let speed = configuredSpeed ?? 1.5
      return simulated || !speed.isFinite ? speed : min(1.5, speed)
    }
    set { configuredSpeed = newValue }
  }
  /// Bound on residual wind speed after station keeping, in any direction (m/s).
  public var wind: Double {
    get {
      let value = residualWind ?? 0
      return simulated || !value.isFinite || value < 0 ? value : max(0.45, value)
    }
    set { residualWind = newValue }
  }
  /// Every item on docs/drone/BENCH.md this airframe has passed. Autonomy needs them all.
  public var proven: Set<String>
  public init(model: String, simulated: Bool, halfExtents: SIMD3<Double>, lens: Lens,
    gimbalRange: ClosedRange<Double>, fullStick: StickCalibration?, flightSeconds: Double,
    proven: Set<String> = [], cameraOffset: SIMD3<Double> = .zero,
    speedCap: Double? = nil, wind: Double? = nil,
    outlineWidth: Double? = nil, outlineTolerance: Double? = nil)
  {
    configuredSpeed = speedCap
    residualWind = wind
    self.cameraOffset = cameraOffset
    self.model = model
    self.simulated = simulated
    self.halfExtents = halfExtents
    self.outlineWidth = outlineWidth
    self.outlineTolerance = outlineTolerance
    self.lens = lens
    self.gimbalRange = gimbalRange
    self.fullStick = fullStick
    self.flightSeconds = flightSeconds
    self.proven = proven
  }

  /// Source compatibility for older simulated clients. Fractional input cannot prove real rates.
  @_disfavoredOverload
  public init(model: String, simulated: Bool, halfExtents: SIMD3<Double>, lens: Lens,
    gimbalRange: ClosedRange<Double>, fullStick s: Sticks, flightSeconds: Double,
    proven: Set<String> = [])
  {
    self.init(model: model, simulated: simulated, halfExtents: halfExtents, lens: lens,
      gimbalRange: gimbalRange, fullStick: simulated
        ? StickCalibration(right: s.right, up: s.up, forward: s.forward, turn: s.turn) : nil,
      flightSeconds: flightSeconds, proven: proven)
  }
}

public enum DroneEvent: Sendable, Equatable {
  public enum Link: Sendable, Equatable {
    case searching
    /// The person must act on the aircraft, such as holding its power button.
    case confirmOnDrone
    case joining, ready
    case lost(String)
  }
  case link(Link)
  case telemetry(Telemetry)
  case video(VideoUnit)
}

public enum DroneFailure: Error, Sendable, Equatable {
  case refused(String), timedOut, notConnected, unsupported
}

public protocol Drone: Sendable {
  var profile: DroneProfile { get }
  /// One stream per connection. Newest video wins: a slow reader loses frames, never gains delay.
  func connect() async -> AsyncStream<DroneEvent>
  /// Refuses while airborne; land first.
  func disconnect() async throws

  /// An acknowledgement is not proof. Callers watch telemetry for the result.
  func takeOff() async throws
  func land() async throws
  /// Pushes down when an ordinary landing is acknowledged but not flown. Never cuts motors in the air.
  func forceLand() async throws
  func confirmLanding() async throws
  /// The adapter repeats the newest value at the model's rate and falls to neutral after 250 ms
  /// without a new one, so a stalled app hovers instead of drifting.
  func setSticks(_ sticks: Sticks) async
  func setGimbal(pitch: Double) async throws
  func setRecording(_ on: Bool) async throws
}


public extension Drone {
  func confirmLanding() async throws { throw DroneFailure.unsupported }
}
