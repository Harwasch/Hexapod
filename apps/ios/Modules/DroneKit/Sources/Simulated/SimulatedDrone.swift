import DroneKit
import Foundation

public enum SimulationFault: String, Sendable, Codable, CaseIterable {
  case lostLink, frozenVideo, wrongPose, ignoredLand, lowBattery, closedDoor, person
  case gust, gpsJump, vehicle, doorBehind, tileFailure, distantBattery
}

/// Truth at exposure. Only the test harness sees this. Tracking consumes picture().
public struct Exposure: Sendable {
  public let time: Double
  public let body, camera: Pose
  public let velocity: SIMD3<Double>
  public let world: SimulatedWorld

  public var glare: Bool {
    let look = Camera(camera).look
    return world.wind != .zero && (look * V(0.8, 0.48, -0.36)).sum() > 0.91
  }

  /// Approximate usable texture from visible relief. Low grass viewed
  /// straight down and glare do not give a long-range anchor.
  public var texture: Double {
    if glare { return 0.08 }
    let frame = Camera(camera)
    if world.boxes[0].finish != .turf { return 0.78 }
    for object in world.boxes.dropFirst() where object.finish != .wire {
      let centre = (object.high + object.low) / 2
      let local = frame.local(centre)
      guard local.z > 0, local.z < 35, abs(local.x) < 0.85 * local.z,
        abs(local.y) < 0.48 * local.z
      else { continue }
      let delta = centre - camera.position
      let length = (delta * delta).sum().squareRoot()
      let to = camera.position + delta * 0.97
      if !world.boxes.dropFirst().contains(where: { box in
        box.finish != .wire && box != object && box.intersects(from: camera.position, to: to)
      }) && length > 0 {
        return 0.72
      }
    }
    return 0.32
  }

  public func picture(width: Int = 480, height: Int = 270, rgb: Bool = true) -> SpinScan.Keyframe {
    world.render(camera: camera, width: width, height: height, time: time, rgb: rgb)
  }
}

public struct SimulationState: Sendable {
  public let now: Double
  public let truth: Exposure
  public let video: Exposure?
  public let telemetry: Telemetry
  public let connected, contact: Bool
  /// Surface gap excluding the runway floor during take-off and landing.
  public let minimumClearance: Double
  public let flight: Telemetry.Flight
  public let faults: Set<SimulationFault>

  /// Reported local tie with a smooth bias and a discontinuous multipath fault.
  /// This observation never supplies the visual lock.
  public var gps: (position: SIMD3<Double>, error: Double) {
    let drift = V(sin(now * 0.11), 0.4, cos(now * 0.07))
    let jump = faults.contains(.gpsJump) ? V(12, 0, -8) : .zero
    return (truth.body.position + drift * 0.65 + jump, 1.2)
  }

  /// No truth velocity, including in the stand-in estimator.
  public var measuredVelocity: SIMD3<Double>? {
    guard let v = telemetry.velocity, let yaw = telemetry.attitude?.y,
      (0...0.5).contains(now - telemetry.receivedAt) else { return nil }
    return V(v.x * cos(yaw) - v.z * sin(yaw), v.y, v.x * sin(yaw) + v.z * cos(yaw))
  }

  /// Synthetic delayed visual estimate. Error varies smoothly over the flight.
  public func estimate(survey: Bool = false, trackerStress: Bool = false) -> PoseEstimate {
    guard let video else { return .init(time: now, state: .searching) }
    let t = video.time
    let phi = Double(video.world.seed % 1000)
    var offset = V(sin(t * 1.7 + phi), sin(t * 1.3), cos(t * 2.2 + phi)) * 0.016
    if video.body.position.y == video.world.launch.position.y { offset = .zero }
    if faults.contains(.wrongPose) { offset.x += 2 }
    func shifted(_ p: Pose) -> Pose {
      let q = p.rotation
      let a = 0.004 * sin(t + phi)
      let r = SIMD4(q.z, q.w, -q.x, -q.y)
      return Pose(position: p.position + offset, rotation: q * cos(a) + r * sin(a))
    }
    let far = (video.body.position - video.world.launch.position)
    let distance = (far * far).sum().squareRoot()
    let confidence = 0.94 - min(0.30, max(0, distance - 3) * 0.024) - (video.glare ? 0.16 : 0)
    if survey {
      // Optional stress envelope from the first C site traces. Neither
      // route retained visual lock beyond 3 m horizontally. Do not
      // fabricate a camera pose once that envelope has been exceeded.
      if trackerStress && hypot(far.x, far.z) >= 3 {
        return PoseEstimate(time: t, state: .lost)
      }
      let weak = video.texture < 0.4 && distance > 3
      let drift = min(0.13, distance * 0.003)
      offset += V(sin(t * 0.14 + phi), 0, cos(t * 0.19 + phi)) * drift
      let sigma = 0.02 + drift + (weak ? 0.055 : 0) + (video.glare ? 0.09 : 0)
      return PoseEstimate(
        time: t, state: .locked, body: shifted(video.body), camera: shifted(video.camera),
        velocity: measuredVelocity, error: sigma, confidence: weak ? 0.58 : max(0.68, confidence),
        velocityError: 0.05)
    }
    return PoseEstimate(
      time: t, state: .locked, body: shifted(video.body), camera: shifted(video.camera),
      velocity: measuredVelocity, error: 0.02, confidence: confidence)
  }
}

/// Virtual time advances only on request. Real time uses phone uptime.
/// Video is already decoded, so subscribe to frames() instead of faking Annex B packets.
public actor SimulatedDrone: Drone {
  public nonisolated let profile = SimulatedWorld.profile
  public enum Clock: Sendable { case virtual, realTime }
  private let clock: Clock
  private var task: Task<Void, Never>?
  private var now = 0.0
  private var world: SimulatedWorld
  private var connected = false
  private var events: DroneEventBuffer?
  private var pictures: AsyncStream<CameraFrame>.Continuation?
  private var flight = Telemetry.Flight.grounded
  private var battery = 100.0
  private var recording = false
  private var position: V
  private var velocity = V.zero
  private var yaw = 0.0, pitch = 0.0, pitchTarget = 0.0, yawSpeed = 0.0
  private var delayedSticks = [(Double, Sticks)]()
  private var input = Sticks.neutral
  private var changed = -Double.infinity
  private var lag = SIMD4<Double>.zero
  private var rng: Noise
  private var lastTelemetry = Telemetry(receivedAt: 0, flight: .unknown)
  private var readings: AircraftReadings
  public var controllerPacket: AircraftReadings.Packet? { readings.packet }
  private var exposures: [Exposure] = []
  private var video: Exposure?
  private var nextPicture = 0.0, nextSample = 0.0
  private var faults: Set<SimulationFault> = []
  private var gustAt = -Double.infinity
  private var lostAt = 0.0, enteredAt = 0.0
  private var personStart = V.zero, personMotion = V.zero
  public private(set) var residual = Trial.Air()
  private var contact = false
  private var minimum = Double.infinity

  public init(world: SimulatedWorld = .init(), clock: Clock = .virtual, readings: AircraftReadings.Mode = .selected) {
    self.readings = AircraftReadings(world: world, mode: readings)
    self.world = world
    self.clock = clock
    position = world.launch.position
    rng = Noise(state: world.seed)
  }

  deinit {
    task?.cancel()
    events?.finish()
    pictures?.finish()
  }

  public func connect() -> AsyncStream<DroneEvent> {
    events?.finish()
    let sink = DroneEventBuffer()
    let stream = sink.stream
    events = sink
    sink.yield(.link(.searching))
    if faults.contains(.lostLink) {
      sink.yield(.link(.lost("Simulated")))
      sink.finish()
      return stream
    }
    connected = true
    sink.yield(.link(.ready))
    if clock == .realTime && task == nil {
      now = ProcessInfo.processInfo.systemUptime
      task = Task { [weak self] in
        while !Task.isCancelled {
          try? await Task.sleep(for: .milliseconds(10))
          guard let self else { break }
          await self.tick()
        }
      }
    }
    return stream
  }

  public func frames() -> AsyncStream<CameraFrame> {
    pictures?.finish()
    let (stream, sink) = AsyncStream<CameraFrame>.makeStream(bufferingPolicy: .bufferingNewest(1))
    pictures = sink
    return stream
  }

  public func disconnect() throws {
    guard flight == .grounded else { throw DroneFailure.refused("Airborne") }
    connected = false
    recording = false
    task?.cancel()
    task = nil
    events?.finish()
    pictures?.finish()
    pictures = nil
    readings.disconnect()
    exposures.removeAll()
    video = nil
  }

  public func takeOff() throws {
    guard connected else { throw DroneFailure.notConnected }
    guard flight == .grounded, battery > 20 else { throw DroneFailure.refused("Unavailable") }
    residual = Trial.Air()
    flight = .takingOff
    minimum = .infinity
    contact = false
    changed = -.infinity
    lag = .zero
  }

  public func land() throws {
    guard connected else { throw DroneFailure.notConnected }
    if !faults.contains(.ignoredLand) { try forceLand() }
  }

  public func forceLand() throws {
    guard connected else { throw DroneFailure.notConnected }
    if flight != .grounded { flight = .landing }
  }

  public func setSticks(_ s: Sticks) {
    guard connected, flight == .flying else { return }
    if Trial.value("command_delay") > 0 {
      delayedSticks.append((now + Trial.value("command_delay"), s))
      return
    }
    input = .init(right: s.right, up: s.up, forward: s.forward, turn: s.turn)
    changed = now
  }

  public func setGimbal(pitch: Double) throws {
    guard connected else { throw DroneFailure.notConnected }
    guard profile.gimbalRange.contains(pitch) else { throw DroneFailure.refused("Pitch") }
    pitchTarget = pitch
  }

  public func setRecording(_ on: Bool) throws {
    guard connected else { throw DroneFailure.notConnected }
    recording = on
  }

  public func inject(_ fault: SimulationFault) {
    guard faults.insert(fault).inserted else { return }
    switch fault {
    case .lostLink:
      connected = false
      lostAt = now
      events?.yield(.link(.lost("Simulated")))
    case .lowBattery, .distantBattery: battery = 9
    case .gust: gustAt = now
    case .gpsJump, .tileFailure: break
    case .vehicle:
      enteredAt = now
      personStart = V(position.x, world.groundHeight(x: position.x), position.z)
      world.moveVehicle(to: personStart)
    case .doorBehind: world.closeDoor()
    case .closedDoor: world.closeDoor()
    case .person:
      enteredAt = now
      let right = V(cos(yaw), 0, sin(yaw))
      let front = V(sin(yaw), 0, -cos(yaw))
      personStart = V(position.x, 0, position.z) + 1.5 * front - right
      personMotion = right * 0.65
      world.movePerson(to: personStart)
    case .frozenVideo, .wrongPose, .ignoredLand: break
    }
  }

  public func state() -> SimulationState {
    .init(
      now: now, truth: exposure(), video: video, telemetry: lastTelemetry, connected: connected,
      contact: contact, minimumClearance: minimum, flight: flight, faults: faults)
  }

  private func exposure() -> Exposure {
    Exposure(
      time: now, body: SimulatedWorld.pose(at: position, yaw: yaw),
      camera: SimulatedWorld.pose(at: position, yaw: yaw, pitch: pitch), velocity: velocity,
      world: world)
  }

  private func tick() {
    guard clock == .realTime, task != nil else { return }
    let t = ProcessInfo.processInfo.systemUptime
    if t - now > 1 { now = t - 1 }
    integrate(until: t)
  }

  @discardableResult
  public func advance(by seconds: Double = 0.05) -> SimulationState {
    if clock == .virtual, seconds > 0, seconds <= 60 { integrate(until: now + seconds) }
    return state()
  }

  private func integrate(until end: Double) {
    while now < end {
      let start = now
      var dt = min(0.01, end - now)
      // Split a tick at onset so no part of the preceding calm interval feels the jet.
      if let onset = world.draught?.start, onset > now { dt = min(dt, onset - now) }
      now += dt
      if faults.contains(.vehicle) && now - enteredAt > 3 { world.moveVehicle(to: nil) }
      if faults.contains(.person) {
        world.movePerson(to: personStart + personMotion * min(3, now - enteredAt))
      }
      if flight != .grounded { move(dt, from: start) }
      pitch += max(-Trial.value("gimbal_rate") * dt, min(Trial.value("gimbal_rate") * dt, pitchTarget - pitch))
      if connected { deliver() }
    }
  }

  private func move(_ dt: Double, from start: Double) {
    battery = max(0, battery - dt * 100 / Trial.value("battery"))
    if battery <= Trial.value("low_battery") || (!connected && now - lostAt >= Trial.value("failsafe")) { flight = .landing }
    let ground = world.groundHeight(x: position.x) + profile.halfExtents.y
    while let first = delayedSticks.first, first.0 <= now {
      (changed, input) = delayedSticks.removeFirst()
    }
    let s = now - changed <= Trial.value("neutral") && connected ? input : .neutral
    lag += (SIMD4(s.right, s.up, s.forward, s.turn) - lag) * (dt / Trial.value("stick_tau"))
    let climbing = flight == .takingOff
    var target = V.zero
    switch flight {
    case .takingOff:
      target.y = min(Trial.value("climb_speed"), 3 * (ground + Trial.value("climb_height") - position.y))
      if position.y > ground + (Trial.value("climb_height") - 0.03) { flight = .flying }
    case .landing:
      // Simulated downward protection holds over a moving obstruction.
      target.y = world.vehicle == nil ? -Trial.value("landing_speed") : 0
    default:
      yawSpeed += (lag.w * Trial.value("turn") - yawSpeed) * (dt / Trial.value("yaw_tau"))
      yaw += dt * yawSpeed
      let x = lag.x * Trial.value("horizontal")
      let z = lag.z * Trial.value("horizontal")
      target = V(x * cos(yaw) + z * sin(yaw), lag.y * Trial.value("vertical"), x * sin(yaw) - z * cos(yaw))
      let speed = (target * target).sum().squareRoot()
      if speed > Trial.value("horizontal") { target *= Trial.value("horizontal") / speed }
      if world.draught == nil {
        // Residual after the simulated aircraft's position controller.
        target += world.wind * (0.012 * sin(now * 0.7))
        target += V(0.006 * sin(now), 0.019 * cos(2.7 * now), 0.007 * sin(now * 0.6)) * Trial.value("hold_wave")
        target.x += Trial.value("wind")
        target += V(rng.sample(), rng.sample(), rng.sample()) * Trial.value("hold_jitter")
      }
    }
    var air = world.doorwayDraught(at: position, time: start)
    if flight == .flying && now - gustAt < 0.65 {
      air += V(0.34, 0, -0.12)
      let speed = sqrt((air * air).sum())
      if speed > profile.wind { air *= profile.wind / speed }
    }
    target += air + world.rotorWash(at: position)
    if flight == .takingOff { target.y = min(Trial.value("climb_speed"), target.y) }
    if flight == .landing && world.vehicle != nil { target.y = 0 }
    let landing = flight == .landing
    residual.apply(seed: world.seed, climbing: climbing, landing: landing, dt: dt, now: now,
      target: &target, yaw: &yaw, noise: &rng)
    var step = (target - velocity) * (dt / Trial.value("velocity_tau"))
    let braking = Trial.value("brake")
    if braking > 0 && flight == .flying {
      let speed = (velocity * velocity).sum().squareRoot()
      if speed > 0 {
        let axis = velocity / speed
        let excess = -(step * axis).sum() - braking * dt
        if excess > 0 { step += axis * excess }
      }
    }
    velocity += step
    if climbing, Trial.value("climb_draught") > 0 { velocity.x = Trial.value("climb_draught") }
    if landing && Trial.value("landing_residual") == 0 {
      velocity.x = 0
      velocity.z = 0
    }
    let old = position
    position += velocity * dt
    let h = profile.yawEnvelope(heading: yaw, uncertainty: abs(yawSpeed) * dt)
    if flight == .flying {
      let gap = position.y - ground - abs(world.slope) * h.x
      minimum = min(minimum, max(0, gap))
      if gap <= 0 { contact = true }
    }
    for box in world.boxes.dropFirst() {
      minimum = min(minimum, box.distance(from: position, halfExtents: h))
      if box.intersects(from: old, to: position, halfExtents: h) { contact = true }
    }
    if position.y <= ground && flight == .landing {
      position.y = ground
      velocity = .zero
      flight = .grounded
      recording = false
      yawSpeed = 0
    }
    residual.observe(climbing: climbing, landing: landing, contact: contact,
      grounded: flight == .grounded, offset: position - world.launch.position)
  }

  private func deliver() {
    if now >= nextSample {
      let v = V(
        velocity.x * cos(yaw) + velocity.z * sin(yaw), velocity.y,
        -velocity.x * sin(yaw) + velocity.z * cos(yaw))
      readings.enqueue(
        Telemetry(
          receivedAt: now + (readings.mode == .perfect ? 0.04 : 0), flight: flight, motorsOn: flight != .grounded,
          batteryPercent: battery, batteryCritical: battery <= Trial.value("low_battery"),
          height: position.y - world.launch.position.y,
          velocity: v, attitude: .init(0, yaw, 0), gimbalPitch: pitch, recording: recording,
          landingDemanded: battery <= Trial.value("low_battery")))
      nextSample = now + (1 / Trial.value("reading_hz") - 0.001)
    }
    let decoded = readings.receive(at: now)
    if decoded != lastTelemetry {
      lastTelemetry = decoded
      events?.yield(.telemetry(decoded))
    }
    if !faults.contains(.frozenVideo) {
      if now >= nextPicture {
        exposures.append(exposure())
        nextPicture = now + Trial.value("native_picture_period")
      }
      while let first = exposures.first, now - first.time >= Trial.value("native_picture_delay") {
        video = exposures.removeFirst()
        if let pictures { pictures.yield(first.picture().picture) }
      }
    }
  }
}
