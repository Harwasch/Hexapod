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
  public nonisolated let profile: DroneProfile
  public enum Clock: Sendable { case virtual, realTime }
  private let clock: Clock
  private var task: Task<Void, Never>?
  private var now = 0.0
  private var world: SimulatedWorld
  private var connected = false
  private var events: DroneEventBuffer?
  private var pictures: AsyncStream<CameraFrame>.Continuation?
  private var moments: AsyncStream<Exposure>.Continuation?
  private var flight = Telemetry.Flight.grounded
  private var battery = 100.0
  private var recording = false
  private var position: V
  private var velocity = V.zero
  private var yaw = 0.0, pitch = 0.0, pitchTarget = 0.0, yawSpeed = 0.0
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
  private var draught: SimulatedDraught?
  private var lostAt = 0.0, enteredAt = 0.0
  private var personStart = V.zero, personMotion = V.zero
  private var contact = false
  private var minimum = Double.infinity

  public init(world: SimulatedWorld = .init(), clock: Clock = .virtual, readings: AircraftReadings.Mode = .selected,
    profile: DroneProfile = SimulatedWorld.profile
  ) {
    self.profile = profile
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
    moments?.finish()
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

  /// Each picture before it is drawn, when it arrives. Drawing it takes longer than a tick, so
  /// whoever shows it does that away from the aircraft.
  public func watch() -> AsyncStream<Exposure> {
    moments?.finish()
    let (stream, sink) = AsyncStream<Exposure>.makeStream(bufferingPolicy: .bufferingNewest(1))
    moments = sink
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
    moments?.finish()
    moments = nil
    readings.disconnect()
    exposures.removeAll()
    video = nil
  }

  public func takeOff() throws {
    guard connected else { throw DroneFailure.notConnected }
    guard flight == .grounded, battery > 20 else { throw DroneFailure.refused("Unavailable") }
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

  /// Test-only environment input. A gust does not change the aircraft profile.
  public func setDraught(_ field: SimulatedDraught?) {
    draught = field
    gustAt = now
  }

  public func inject(_ fault: SimulationFault) {
    guard faults.insert(fault).inserted else { return }
    switch fault {
    case .lostLink:
      connected = false
      lostAt = now
      events?.yield(.link(.lost("Simulated")))
    case .lowBattery, .distantBattery: battery = 9
    // The fault injector represents an open window, beyond the internal-door limit.
    case .gust: setDraught(.init(near: 2, far: 2, duration: 0.65))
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
      pitch += max(-1.5 * dt, min(1.5 * dt, pitchTarget - pitch))
      if connected { deliver() }
    }
  }

  private func move(_ dt: Double, from start: Double) {
    battery = max(0, battery - dt * 100 / profile.flightSeconds)
    if battery <= 10 || (!connected && now - lostAt >= 2) { flight = .landing }
    let ground = world.groundHeight(x: position.x) + profile.halfExtents.y
    let s = now - changed < Draught.hold && connected ? input : .neutral
    lag += (SIMD4(s.right, s.up, s.forward, s.turn) - lag) * (dt / 0.075)
    var target = V.zero
    switch flight {
    case .takingOff:
      target.y = min(0.60, 3 * (ground + 1.2 - position.y))
      if position.y > ground + 1.17 { flight = .flying }
    case .landing:
      // Simulated downward protection holds over a moving obstruction.
      target.y = world.vehicle == nil ? -0.42 : 0
    default:
      let rates = profile.fullStick
      yawSpeed += (lag.w * (rates?.turn ?? 0) - yawSpeed) * (dt / 0.12)
      yaw += dt * yawSpeed
      let x = lag.x * (rates?.right ?? 0)
      let z = lag.z * (rates?.forward ?? 0)
      target = V(x * cos(yaw) + z * sin(yaw), lag.y * (rates?.up ?? 0), x * sin(yaw) - z * cos(yaw))
      let speed = (target * target).sum().squareRoot()
      if speed > profile.speedCap { target *= profile.speedCap / speed }
      if world.draught == nil {
        // Residual after the simulated aircraft's position controller.
        target += world.wind * (0.012 * sin(now * 0.7))
        target += V(0.006 * sin(now), 0.019 * cos(2.7 * now), 0.007 * sin(now * 0.6))
        target += V(rng.sample(), rng.sample(), rng.sample()) * 0.018
      }
    }
    var air = world.doorwayDraught(at: position, time: start)
    if draught == nil && flight == .flying && now - gustAt < 0.65 {
      air += V(0.34, 0, -0.12)
      let speed = sqrt((air * air).sum())
      if speed > profile.wind { air *= profile.wind / speed }
    }
    target += air + world.rotorWash(at: position)
    if flight == .takingOff { target.y = min(0.60, target.y) }
    if flight == .landing && world.vehicle != nil { target.y = 0 }
    let old = position
    if let draught {
      // Retain the velocity servo but limit available lateral brake.
      // The changing air continues to act while the controller brakes.
      let control = min(0.9, max(-0.9, (target.x - velocity.x) / 0.22))
      let wind = draught.change(z: position.z, elapsed: now - gustAt)
      let forced = Draught.change(speed: velocity.x, wind: wind, k: draught.k,
        control: control, dt: dt)
      velocity += (target - velocity) * (dt / 0.16)
      velocity.x = forced.speed
      position += velocity * dt
      position.x = old.x + forced.distance
    } else {
      velocity += (target - velocity) * (dt / 0.16)
      position += velocity * dt
    }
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
    if let room = world.scanned {
      minimum = min(
        minimum, room.clearance(at: position, halfExtents: h, above: SimulatedWorld.skirting))
      if room.touches(from: old, to: position, halfExtents: h, above: SimulatedWorld.skirting) {
        contact = true
      }
    }
    if position.y <= ground && flight == .landing {
      position.y = ground
      velocity = .zero
      flight = .grounded
      recording = false
      yawSpeed = 0
    }
  }

  private func deliver() {
    if now >= nextSample {
      let v = V(
        velocity.x * cos(yaw) + velocity.z * sin(yaw), velocity.y,
        -velocity.x * sin(yaw) + velocity.z * cos(yaw))
      readings.enqueue(
        Telemetry(
          receivedAt: now + (readings.mode == .perfect ? 0.04 : 0), flight: flight, motorsOn: flight != .grounded,
          batteryPercent: battery, batteryCritical: battery <= 10,
          height: position.y - world.launch.position.y,
          velocity: v, attitude: .init(0, yaw, 0), gimbalPitch: pitch, recording: recording,
          landingDemanded: battery <= 10))
      nextSample = now + 0.049
    }
    let decoded = readings.receive(at: now)
    if decoded != lastTelemetry {
      lastTelemetry = decoded
      events?.yield(.telemetry(decoded))
    }
    if !faults.contains(.frozenVideo) {
      if now >= nextPicture {
        exposures.append(exposure())
        nextPicture = now + 0.059
      }
      while let first = exposures.first, now - first.time >= 0.10 {
        video = exposures.removeFirst()
        if let pictures { pictures.yield(first.picture().picture) }
        moments?.yield(first)
      }
    }
  }
}


extension SimulatedWorld {
  // One local flow field. Preserve the resultant direction at a corner
  // but never multiply the available wash by the number of mesh pieces.
  func obstaclePush(at point: SIMD3<Double>) -> SIMD3<Double> {
    var sum = SIMD3<Double>.zero
    var nearest = 0.47
    for box in boxes where box.high.y > 0 {
      let delta = point - point.clamped(lowerBound: box.low, upperBound: box.high)
      let distance = sqrt((delta * delta).sum())
      guard distance > 0, distance < 0.47 else { continue }
      nearest = min(nearest, distance)
      sum += delta * ((0.47 - distance) * 0.25 / distance)
    }
    let length = sqrt((sum * sum).sum())
    let limit = (0.47 - nearest) * 0.25
    return length > limit ? sum * (limit / length) : sum
  }
}
