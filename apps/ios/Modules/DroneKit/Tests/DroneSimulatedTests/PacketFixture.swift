// Test-only copy of F 17ae34bf8 SimulatedReceiver and AircraftReadings.
// Only the imports and access modifiers differ from the original.
import Foundation
@testable import DroneKit
@testable import DroneSimulated

/// Simulator-only bridge to the aircraft parser. No transport or command authority.
struct SimulatedReceiver: Sendable {
  private var observations = Observations()

  init() {}

  mutating func receive(
    sequence: UInt16, motion: [UInt8], power: [UInt8], gimbal: [UInt8],
    recording: Bool, at time: Double
  ) -> Telemetry? {
    guard motion.count == 85, power.count == 10, gimbal.count == 50 else { return nil }
    var camera = [UInt8](repeating: 0, count: 60)
    camera[0] = recording ? 128 : 0
    camera[4] = 1
    let packets = [
      DUML(from: 3, to: 2, seq: sequence, set: 3, id: 0x55, body: power),
      DUML(from: 4, to: 2, seq: sequence, set: 4, id: 5, body: gimbal),
      DUML(from: 1, to: 2, seq: sequence, set: 2, id: 0x80, body: camera),
      DUML(from: 3, to: 14, seq: sequence, set: 3, id: 0x43, body: motion),
    ]
    var result: Telemetry?
    for frame in packets {
      guard let decoded = DUML.decode(frame.encode()) else { return nil }
      result = observations.receive(decoded, at: time)
    }
    return result
  }
}

/// A separate seeded receiver per flight. World motion is sampled at the
/// source clock. Only decoded packets that have arrived can be read.
struct AircraftReadings: Sendable {
  enum Mode: String, CaseIterable, Sendable {
    case realistic, missing, zero, wrong
    case perfect = "perfect-readings"

    static var selected: Self {
      Mode(rawValue: ProcessInfo.processInfo.environment["DRONE_READINGS"] ?? "") ?? .realistic
    }
  }

  enum Scene: Sendable {
    case room, plainFloor, grass
    init(_ world: SimulatedWorld) {
      self = world.home == 8 ? .plainFloor : world.home == 9 || world.home == 7 ? .grass : .room
    }
  }

  /// FC 03/43, FC 03/55 and 04/05 bodies. Peers must not synthesize
  /// a new packet from an old reading when nothing arrived.
  struct Packet: Sendable, Codable, Equatable {
    let sequence: UInt16
    let motion, power, gimbal: [UInt8]
    let sampledAt, receivedAt: Double
  }

  private struct Pending: Sendable {
    let packet: Packet
    let truth: Telemetry
  }
  let mode: Mode
  let speedScale: Double
  private let phase, yawBias, yawWave, gaugeBias: Double
  private var rng: Noise
  private var receiver = SimulatedReceiver()
  private var pending: [Pending] = []
  private var next: UInt64 = 0
  private var delivered: UInt64 = 0
  private var start: Double?
  private var previous = -Double.infinity
  private var clock = -Double.infinity
  private(set) var latest = Telemetry(receivedAt: 0, flight: .unknown)
  private(set) var packet: Packet?

  init(seed: UInt64, scene: Scene = .room, mode: Mode = .selected) {
    self.mode = mode
    var noise = Noise(state: seed ^ 0xa73c_861a_a484_175f)
    // Every magnitude below is assumed for simulation, pending BENCH.md.
    // Session-wide calibration and slow, correlated residuals are shared
    // by all samples. Grass and plain floors challenge visual ground speed.
    speedScale = 1 + noise.sample() * (scene == .room ? 0.05 : 0.09)
    phase = noise.sample() * .pi
    yawBias = 2 * noise.sample()
    yawWave = scene == .grass ? 1.5 : 4
    gaugeBias = noise.sample() * 1.5
    rng = noise
  }

  init(world: SimulatedWorld, mode: Mode = .selected) {
    self.init(seed: world.seed, scene: Scene(world), mode: mode)
  }

  mutating func disconnect() {
    pending.removeAll()
    packet = nil
    latest = Telemetry(receivedAt: 0, flight: .unknown)
  }

  /// Input velocity is body right/up/back. FC 03/43 instead quantizes
  /// world forward/right/down before Observations rotates by reported yaw.
  mutating func enqueue(_ truth: Telemetry) {
    let time = truth.receivedAt
    let angles = truth.attitude ?? .zero
    let v = truth.velocity ?? .zero
    let h = truth.height ?? 0
    let gimbal = truth.gimbalPitch ?? 0
    guard time.isFinite, time >= 0, time > previous, time >= clock,
      abs(h) < 3000, abs(gimbal) <= .pi,
      (angles * angles).sum() < 1e12, (v * v).sum() < 900,
      (0...100).contains(truth.batteryPercent ?? 0)
    else { return }
    if start == nil { start = time }
    previous = time
    let t = time - (start ?? time)
    next &+= 1
    let drop = rng.sample() < -0.97
    let late = rng.sample() < -0.96
    let latency = 0.040 + 0.015 * rng.sample() + (late ? 0.22 + 0.10 * rng.sample() : 0)
    let deg = Double.pi / 180
    let yaw = angles.y
    let drift = yawWave * sin(phase + t / 37)
    let measured = yaw + deg * (yawBias + drift + 0.12 * rng.sample())
    let right = cos(yaw) * v.x - sin(yaw) * v.z
    let forward = -sin(yaw) * v.x - cos(yaw) * v.z
    var speed = V(forward, right, -v.y) * speedScale
    for i in 0...2 {
      speed[i] += 0.025 * sin(phase + t / 23 + Double(i) * 2) + 0.015 * rng.sample()
    }
    switch mode {
    case .zero, .missing: speed = .zero
    case .wrong: speed = -1.6 * speed + V(0.4, -0.3, 0.1)
    default: break
    }
    // Source: Neo2/Observations.swift, signed little-endian decimetres
    // and decimetres/s, tenths of degrees, whole battery percentage.
    func put(_ value: Double, _ offset: Int, _ bytes: inout [UInt8]) {
      let raw = UInt16(bitPattern: Int16(clamping: Int((value * 10).rounded())))
      bytes[offset] = UInt8(truncatingIfNeeded: raw)
      bytes[offset + 1] = UInt8(raw >> 8)
    }
    var motion = [UInt8](repeating: 0, count: 85)
    let pressure = 0.07 * sin(phase + t / 32) + 0.02 * rng.sample()
    put(h + pressure, 16, &motion)
    for i in 0...2 { put(speed[i], 18 + 2 * i, &motion) }
    put(angles.x / deg + 0.25 * rng.sample(), 24, &motion)
    put(angles.z / deg + 0.25 * rng.sample(), 26, &motion)
    put(atan2(sin(measured), cos(measured)) / deg, 28, &motion)
    motion[30] = truth.flight == .landing ? 12 : 6
    switch truth.flight {
    case .grounded: motion[32] = 0
    case .takingOff: motion[32] = 8
    case .flying, .landing: motion[32] = 12
    case .unknown: motion[32] = 2
    }
    var pitch = [UInt8](repeating: 0, count: 50)
    put(gimbal / deg + 0.35 * sin(phase + t / 19) + 0.12 * rng.sample(), 0, &pitch)
    var power = [UInt8](repeating: 0, count: 10)
    power[0] = truth.batteryCritical ? 8 : 0
    let charge = (truth.batteryPercent ?? 0) + gaugeBias + 0.35 * rng.sample()
    power[8] = truth.batteryPercent == nil ? 255 : UInt8(max(0, min(100, charge.rounded())))
    // Standalone protocol comparisons can remove noise and latency but
    // cannot remove wire quantization. In-process comparisons return truth.
    if mode == .perfect {
      put(h, 16, &motion)
      put(forward, 18, &motion)
      put(right, 20, &motion)
      put(-v.y, 22, &motion)
      put(angles.x / deg, 24, &motion)
      put(angles.z / deg, 26, &motion)
      put(atan2(sin(yaw),cos(yaw)) / deg, 28, &motion)
      put(gimbal / deg, 0, &pitch)
      power[8] = truth.batteryPercent.map { UInt8($0.rounded()) } ?? 255
    }
    guard !drop || mode == .perfect else { return }
    let raw = Packet(
      sequence: UInt16(truncatingIfNeeded: next), motion: motion, power: power, gimbal: pitch,
      sampledAt: time, receivedAt: mode == .perfect ? time : time + latency)
    pending.append(Pending(packet: raw, truth: truth))
    pending.sort { $0.packet.receivedAt < $1.packet.receivedAt }
  }

  /// Drains the simulated link. An old packet cannot refresh even the
  /// gimbal channel. A lost sample leaves the prior timestamp unchanged.
  @discardableResult
  mutating func receive(at time: Double) -> Telemetry {
    guard time.isFinite, time >= clock else { return latest }
    clock = time
    while let head = pending.first, head.packet.receivedAt <= time {
      pending.removeFirst()
      let wire = head.packet
      let truth = head.truth
      guard wire.sampledAt > (packet?.sampledAt ?? -.infinity) else { continue }
      guard
        var value = receiver.receive(
          sequence: wire.sequence, motion: wire.motion, power: wire.power, gimbal: wire.gimbal,
          recording: truth.recording ?? false, at: wire.receivedAt)
      else { continue }
      delivered &+= 1
      if mode == .perfect {
        value = truth
        value.sourceOrder = truth.sourceOrder ?? delivered
      }
      if truth.velocity == nil || mode == .missing { value.velocity = nil }
      if truth.height == nil { value.height = nil }
      if truth.attitude == nil { value.attitude = nil }
      if truth.gimbalPitch == nil { value.gimbalPitch = nil }
      if truth.recording == nil { value.recording = nil }
      value.landingDemanded = value.landingDemanded || truth.landingDemanded
      latest = value
      packet = wire
    }
    return latest
  }

  /// For scripts already sampled at a fixed cadence. No future interpolation.
  mutating func sample(_ truth: Telemetry) -> Telemetry {
    enqueue(truth)
    return receive(at: truth.receivedAt)
  }
}
