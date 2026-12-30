import DroneKit
import Foundation
import Synchronization

protocol DroneDecoder: Sendable {
  func decode(_ unit: VideoUnit, lens: Lens) async throws -> CameraFrame?
}

protocol DronePreview: Sendable {
  func send(
    frame: CameraFrame, depth: DepthView?, pose: PoseEstimate,
    telemetry: Telemetry, leg: Int) async
}

protocol MissionGuard: Sendable {
  func observe(_ sample: Telemetry) async
  func steer(_ wish: FlightWish, pose: PoseEstimate, at: Double, space: any FreeSpace) async
  func launch() async throws
  func stop() async
  func land() async
  func setRecording(_ on: Bool) async throws
}

extension FlightGuard: MissionGuard {
  func launch() async throws { try await takeOff() }
  func steer(_ wish: FlightWish, pose: PoseEstimate, at: Double, space: any FreeSpace) {
    update(wish: wish, pose: pose, pictureAt: at, space: space)
  }
}

struct MissionDisplay: Sendable {
  var flow: DroneFlow
  var progress = ScanProgress()
  var picture: CameraFrame?
  var depth: DepthView?
  var body: Pose?
  var log = [FlightSample]()
  var checkpoint: Data?
  var canLaunch = false
}

/// Buffer one immutable snapshot by reference. Never carry the entire set of
/// SIMD values in AsyncStream's internal queue or across iterator suspension.
final class MissionSnapshot: Sendable {
  let display: MissionDisplay
  init(_ display: MissionDisplay) { self.display = display }
}

/// One actor per battery. Incoming telemetry bypasses decoding, tracking and networking.
/// Stop has its own path directly to the guard, including while the launch ACK is suspended.
actor DroneMission {
  private let aircraft: any Drone
  private let safety: any MissionGuard
  private let tracking: any DroneTracking
  private let explorer: any DroneExploring
  private let decoder: any DroneDecoder
  private let preview: (any DronePreview)?
  private let clock: @Sendable () -> Double
  private let cancelled = Mutex(false)
  private let output: AsyncStream<MissionSnapshot>.Continuation
  nonisolated let displays: AsyncStream<MissionSnapshot>
  nonisolated let profile: DroneProfile
  private var display: MissionDisplay
  private var watching: Task<Void, Never>?
  private var updates: Task<Void, Never>?
  private var prepared = false
  private var pending: VideoUnit?
  private var busy = false
  private var sending = false
  private var recordingRequested = false
  private var lastVideo = -Double.infinity
  private var lastLock = -Double.infinity
  private var lastPreview = -Double.infinity
  private var hasStarted = false
  private var log = [FlightSample]()

  init(
    aircraft: any Drone, tracking: any DroneTracking, explorer: any DroneExploring,
    decoder: any DroneDecoder, preview: (any DronePreview)? = nil, flow: DroneFlow,
    clock: @escaping @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime },
    guardFactory: @Sendable (any Drone) -> any MissionGuard = { FlightGuard(drone: $0) }
  ) {
    self.aircraft = aircraft
    profile = aircraft.profile
    safety = guardFactory(aircraft)
    self.tracking = tracking
    self.explorer = explorer
    self.decoder = decoder
    self.preview = preview
    self.clock = clock
    display = MissionDisplay(flow: flow)
    (displays, output) = AsyncStream.makeStream(bufferingPolicy: .bufferingNewest(1))
  }

  func connect() {
    guard watching == nil, !hasStarted else { return }
    display.flow.pair()
    publish()
    watching = Task { [weak self, aircraft] in
      for await event in await aircraft.connect() {
        guard !Task.isCancelled else { return }
        await self?.receive(event)
      }
      if !Task.isCancelled { await self?.receive(.link(.lost("closed"))) }
    }
    updates = Task { [weak self] in
      while !Task.isCancelled {
        try? await Task.sleep(for: .milliseconds(125))
        guard let self else { return }
        await self.refresh()
      }
    }
  }

  func place(scan: SpinScan, space: ScanSpace) async throws {
    guard display.flow.stage == .place, !prepared, scan.launch.sound else {
      throw DroneFailure.notConnected
    }
    try await tracking.begin(scan: scan, profile: profile)
    try await explorer.begin(
      scan: scan, space: space, profile: profile, resume: display.flow.resume)
    guard display.flow.stage == .place else { throw DroneFailure.notConnected }
    prepared = true
    display.flow.placed()
    publish()
  }

  @discardableResult func slide(_ fraction: Double) async -> Bool {
    let now = clock()
    guard prepared, !hasStarted, !cancelled.withLock({ $0 }),
      FlightGuardCore.eligible(profile), DroneFlow.fresh(lastLock, at: now),
      display.flow.slide(fraction, now: now)
    else { return false }
    hasStarted = true
    publish()
    do {
      try await safety.launch()
      return true
    } catch {
      stop()
      return false
    }
  }

  nonisolated func stop(background: Bool = false) {
    cancelled.withLock { $0 = true }
    Task.detached(priority: .high) { [safety] in
      if background { await safety.land() } else { await safety.stop() }
    }
    Task { await markStopped() }
  }

  private func markStopped() {
    display.flow.stop()
    publish()
  }

  func close() async throws {
    guard !display.flow.stage.needsStop else {
      stop(background: true)
      return
    }
    updates?.cancel()
    watching?.cancel()
    prepared = false
    output.finish()
    try await aircraft.disconnect()
  }

  private func publish() {
    let now = clock()
    display.canLaunch =
      display.flow.stage == .ready && FlightGuardCore.eligible(profile)
      && DroneFlow.fresh(lastLock, at: now) && !cancelled.withLock { $0 }
      && display.flow.telemetry.map {
        DroneFlow.fresh($0.receivedAt, at: now)
          && $0.confirmedGround && !$0.batteryCritical
          && $0.landingReason == nil && (0...100).contains($0.batteryPercent ?? -1)
      } == true
    output.yield(MissionSnapshot(display))
  }

  private func refresh() {
    let previous = display.flow.stage
    let now = clock()
    display.flow.refresh(now: now)
    if let frame = display.picture, !DroneFlow.fresh(frame.time, at: now) {
      display.picture = nil
      display.body = nil
      publish()
    } else if display.flow.stage != previous || display.canLaunch {
      publish()
    }
  }

  func receive(_ event: DroneEvent) async {
    switch event {
    case .link(let value):
      display.flow.link(value)
      if case .lost = value, display.flow.stage.needsStop { stop() }
      publish()
    case .telemetry(let t):
      guard display.flow.receive(t, now: clock()) else { return }
      await safety.observe(t)
      if display.flow.stage == .stop && !cancelled.withLock({ $0 }) { stop() }
      if display.flow.stage == .swap {
        prepared = false
        display.log = log
        pending = nil
        publish()
        if recordingRequested { Task { try? await safety.setRecording(false) } }
        display.checkpoint = try? await explorer.saved()
      } else if t.flight == .flying && t.motorsOn == true && hasStarted
        && !recordingRequested && !cancelled.withLock({ $0 })
      {
        recordingRequested = true
        Task { try? await safety.setRecording(true) }
      }
      publish()
    case .video(let unit):
      guard prepared, unit.receivedAt > lastVideo, DroneFlow.fresh(unit.receivedAt, at: clock()),
        !unit.annexB.isEmpty, unit.annexB.count <= 8 * 1024 * 1024
      else { return }
      lastVideo = unit.receivedAt
      pending = unit
      if !busy {
        busy = true
        Task { await drain() }
      }
    }
  }

  /// Keep SIMD poses and the matching telemetry together across suspension points.
  /// Large inlined async frames overflowed Swift 6.2's task allocation under ASan.
  private final class Observation: Sendable {
    let frame: CameraFrame
    let telemetry: Telemetry
    let pose: PoseEstimate
    let depth: DepthView?

    init(_ frame: CameraFrame, _ t: Telemetry, _ estimate: PoseEstimate, _ view: DepthView?) {
      self.frame = frame
      telemetry = t
      guard estimate.time == frame.time, estimate.state == .locked, estimate.body?.sound == true,
        (0...0.3).contains(estimate.error), (0.15...1).contains(estimate.confidence)
      else {
        pose = PoseEstimate(time: frame.time, state: .lost)
        depth = nil
        return
      }
      pose = estimate
      depth =
        view?.usable == true && view?.time == frame.time
          && view?.camera == estimate.camera && view?.lens == frame.lens ? view : nil
    }
  }

  private func drain() async {
    defer { busy = false }
    while let unit = pending, prepared {
      pending = nil
      guard let frame = try? await decoder.decode(unit, lens: profile.lens), frame.usable,
        frame.time == unit.receivedAt, frame.lens == profile.lens,
        prepared, DroneFlow.fresh(frame.time, at: clock()), let t = display.flow.telemetry
      else { continue }
      display.picture = frame
      let observation = await track(frame, t)
      guard prepared, DroneFlow.fresh(frame.time, at: clock()) else { continue }
      if let depth = observation.depth {
        await explorer.observe(depth)
        display.depth = depth
      }
      await guide(observation)
    }
  }

  private func track(_ frame: CameraFrame, _ t: Telemetry) async -> Observation {
    let pose = await tracking.track(frame, telemetry: t)
    return Observation(frame, t, pose, await tracking.takeDepth())
  }

  private func guide(_ observation: Observation) async {
    guard prepared else { return }
    let wish: FlightWish
    if observation.pose.state == .locked && observation.telemetry.flight == .flying {
      wish = await explorer.wish(
        pose: observation.pose, telemetry: observation.telemetry, now: clock())
    } else {
      wish = FlightWish(phase: .hover)
    }
    let space = await explorer.freeSpace()
    let now = clock()
    guard prepared, DroneFlow.fresh(observation.frame.time, at: now),
      DroneFlow.fresh(observation.telemetry.receivedAt, at: now)
    else { return }
    record(observation, phase: wish.phase, now: now)
    if !cancelled.withLock({ $0 }) {
      await safety.steer(wish, pose: observation.pose, at: observation.frame.time, space: space)
    }
    sendPreview(observation, now: now)
    let progress = await explorer.progress()
    if (0...1).contains(progress.coverage) { display.progress = progress }
    publish()
  }

  private func record(_ observation: Observation, phase: FlightWish.Phase, now: Double) {
    let pose = observation.pose
    let frame = observation.frame
    lastLock = pose.state == .locked ? frame.time : -.infinity
    if hasStarted, observation.telemetry.flight == .flying,
      let camera = pose.camera, camera.sound, let body = pose.body, log.count < 250_000
    {
      log.append(
        FlightSample(
          leg: display.flow.leg, time: frame.time, camera: camera, body: body,
          signature: FrameIdentity.signature(frame)))
    }
    display.body = pose.body
    display.flow.tracked(pose, phase: phase, now: now)
  }

  private func sendPreview(_ observation: Observation, now: Double) {
    guard let preview, hasStarted, !sending, now - lastPreview >= 1 else { return }
    sending = true
    lastPreview = now
    let leg = display.flow.leg
    Task {
      await preview.send(
        frame: observation.frame, depth: observation.depth, pose: observation.pose,
        telemetry: observation.telemetry, leg: leg)
      sending = false
    }
  }
}
