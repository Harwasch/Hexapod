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

/// The guard's word on the landing. Nothing else may call a flight over.
struct GuardStatus: Sendable, Equatable {
  var landing = false
  var needsHelp = false
  var landed = false
}

protocol MissionGuard: Sendable {
  func previewMission(_ draft: Mission) async -> MissionPreview?
  func confirmByPersonPress(
    _ shown: MissionPreview, current: Mission, using controls: MissionControls
  ) async -> Mission?
  func observe(_ sample: Telemetry) async
  func steer(
    _ wish: FlightWish, pose: PoseEstimate, at: Double, space: any FreeSpace, home: ReturnBudget
  ) async
  func status() async -> GuardStatus
  /// One press of a person who looked at the ground.
  func landHere() async
  func launch() async throws
  func stop() async
  func land() async
  func setRecording(_ on: Bool) async throws
}

extension FlightGuard: MissionGuard {
  func launch() async throws { try await takeOff() }
  func steer(
    _ wish: FlightWish, pose: PoseEstimate, at: Double, space: any FreeSpace, home: ReturnBudget
  ) {
    update(wish: wish, pose: pose, pictureAt: at, space: space, returnBudget: home)
  }
  func status() -> GuardStatus {
    guard let decision else { return GuardStatus() }
    return GuardStatus(
      landing: decision.landing, needsHelp: decision.needsHelp, landed: decision.landed)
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
  /// Where the drone may fly. Draw exactly this while Ready: the slide is the person's yes to it.
  var area: MissionPreview?
}

extension Mission {
  /// One room, inside the walls the person saw and moved. Its outline is read in 5 cm steps.
  static func room(_ space: ScanSpace) -> Mission {
    let area = Area(
      AreaProposal(id: "room", name: "Room", source: .spin, outline: space.outline, error: 0.05))
    return Mission(scan: [area], mayFly: [area], heightLimit: space.ceiling)
  }
}

/// The newest display, handed to the screens as one reference instead of a copy of every field.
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
  private let journal: FlightJournal?
  /// A person's permission to fly. Only `slide` uses it.
  private let controls: MissionControls?
  private let ceiling: Double
  private var draft: Mission?
  private var shownAt = -Double.infinity
  private var approvedAt: Double?
  private let cancelled = Mutex(false)
  /// iOS stops the video decoder off screen, so pictures from then on prove nothing.
  private let away = Mutex(false)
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
  private var explored = false
  private var marked = false
  private var ended = false
  private var closed = false
  private var log = [FlightSample]()

  init(
    aircraft: any Drone, tracking: any DroneTracking, explorer: any DroneExploring,
    decoder: any DroneDecoder, preview: (any DronePreview)? = nil, flow: DroneFlow,
    journal: FlightJournal? = nil, ceiling: Double? = nil,
    clock: @escaping @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime },
    guardFactory: @Sendable (any Drone, MissionControls?) -> any MissionGuard = {
      FlightGuard(drone: $0, controls: $1)
    }
  ) {
    self.aircraft = aircraft
    profile = aircraft.profile
    // Without a measured room the guard can only land. The outline and the drone share the spin's
    // own coordinates, so nothing is lost tying one to the other.
    controls = ceiling.map { MissionControls(aircraftCeiling: $0, legalCeiling: $0, tieError: 0) }
    self.ceiling = ceiling ?? -.infinity
    safety = guardFactory(aircraft, controls)
    self.tracking = tracking
    self.explorer = explorer
    self.decoder = decoder
    self.preview = preview
    self.clock = clock
    // A simulated drone does not outlive the app.
    self.journal = journal ?? (aircraft.profile.simulated ? nil : .device)
    display = MissionDisplay(flow: flow)
    (displays, output) = AsyncStream.makeStream(bufferingPolicy: .bufferingNewest(1))
  }

  func connect() {
    guard watching == nil, !hasStarted, !closed else { return }
    if display.flow.stage.needsStop { stop() } else { display.flow.pair() }
    publish()
    watching = Task { [weak self, aircraft] in
      while !Task.isCancelled {
        for await event in await aircraft.connect() {
          guard !Task.isCancelled else { return }
          await self?.receive(event)
        }
        guard !Task.isCancelled, await self?.dropped() == true else { return }
        try? await Task.sleep(for: .milliseconds(500))
      }
    }
    updates = Task { [weak self] in
      while !Task.isCancelled {
        try? await Task.sleep(for: .milliseconds(125))
        guard let self else { return }
        await self.refresh()
      }
    }
  }

  /// The stream is over. An adapter that gives up while its drone may still fly is asked again.
  private func dropped() async -> Bool {
    await receive(.link(.lost("closed")))
    ended = !display.flow.stage.needsStop
    return !ended
  }

  func place(scan: SpinScan, space: ScanSpace) async throws {
    guard display.flow.stage == .place, !prepared, scan.launch.sound else {
      throw DroneFailure.notConnected
    }
    try await tracking.begin(scan: scan, profile: profile)
    try await explorer.begin(
      scan: scan, space: space, profile: profile, resume: display.flow.resume)
    explored = true
    guard display.flow.stage == .place else { throw DroneFailure.notConnected }
    prepared = true
    draft = .room(space)
    display.flow.placed()
    await show()
    publish()
  }

  /// The guard forgets what it showed after a minute, so the same outline is presented again.
  private func show() async {
    guard let draft, display.flow.stage == .ready, approvedAt == nil else { return }
    shownAt = clock()
    let area = await safety.previewMission(draft)
    if approvedAt == nil { display.area = area }
  }

  /// `shown` is the outline that was on the screen under the person's finger.
  private func approve(_ shown: MissionPreview?) async -> Bool {
    if approvedAt != nil { return true }
    guard let shown, shown === display.area, let draft, let controls else { return false }
    let now = clock()
    guard
      let mission = await safety.confirmByPersonPress(shown, current: draft, using: controls),
      (try? await explorer.configure(
        mission: mission, aircraftCeiling: ceiling, legalCeiling: ceiling)) != nil
    else {
      await show()
      publish()
      return false
    }
    approvedAt = now
    return true
  }

  /// Read at the moment of the slide, not when the screen was last drawn.
  private func launchable(at now: Double) -> Bool {
    guard prepared, !hasStarted, !cancelled.withLock({ $0 }), display.flow.stage == .ready,
      display.area != nil || approvedAt != nil, FlightGuardCore.eligible(profile),
      DroneFlow.fresh(lastLock, at: now), let t = display.flow.telemetry
    else { return false }
    return DroneFlow.fresh(t.receivedAt, at: now) && t.confirmedGround && !t.batteryCritical
      && t.landingReason == nil && (0...100).contains(t.batteryPercent ?? -1)
  }

  @discardableResult func slide(_ fraction: Double, shown: MissionPreview?) async -> Bool {
    guard launchable(at: clock()), (0.94...1).contains(fraction), await approve(shown) else {
      return false
    }
    // Everything again: the approval took time, and Stop may have come in between.
    let now = clock()
    guard launchable(at: now), display.flow.slide(fraction, now: now) else { return false }
    hasStarted = true
    // Without a record on disk a restart would forget this flight, so then there is no flight.
    guard mark() else {
      hasStarted = false
      display.flow.refused()
      publish()
      return false
    }
    publish()
    do {
      try await safety.launch()
      return true
    } catch {
      let status = await safety.status()
      if !status.landing && !status.landed && !cancelled.withLock({ $0 }) {
        hasStarted = false
        display.flow.refused()
        settled()
        publish()
      } else {
        stop()
      }
      return false
    }
  }

  private func mark() -> Bool {
    guard !marked, let journal else { return true }
    marked = (try? journal.mark(.init(model: profile.model, leg: display.flow.leg))) != nil
    return marked
  }

  private func settled() {
    // If the file will not go, the next open looks for a drone that is already down: safe.
    try? journal?.clear()
    marked = false
  }

  nonisolated func stop(background: Bool = false) {
    cancelled.withLock { $0 = true }
    if background { away.withLock { $0 = true } }
    Task.detached(priority: .high) { [safety] in
      if background { await safety.land() } else { await safety.stop() }
    }
    Task { await markStopped() }
  }

  /// The app is on screen again. The landing goes on, now with pictures of the ground.
  nonisolated func resume() { away.withLock { $0 = false } }

  /// Only while the drone hovers over ground the guard cannot clear, and only from a person's press.
  @discardableResult func landHere() async -> Bool {
    guard display.flow.stage == .obstructed else { return false }
    cancelled.withLock { $0 = true }
    await safety.landHere()
    return true
  }

  /// For a drone that cannot answer any more. Someone has seen it on the ground.
  @discardableResult func confirmGround() async -> Bool {
    guard [.reconnecting, .unresolved].contains(display.flow.stage), display.flow.grounded()
    else { return false }
    await finish()
    return true
  }

  func resolved() async {
    while display.flow.stage.needsStop && !Task.isCancelled {
      try? await Task.sleep(for: .milliseconds(100))
    }
  }

  private func markStopped() {
    display.flow.stop()
    publish()
  }

  /// Refuses in flight: letting go of the radio would leave nobody to land the drone.
  func close() async throws {
    guard !closed else { return }
    guard !display.flow.stage.needsStop else {
      if !cancelled.withLock({ $0 }) { stop(background: true) }
      throw DroneFailure.refused("Land first")
    }
    if watching != nil && !ended { try await aircraft.disconnect() }
    closed = true
    updates?.cancel()
    watching?.cancel()
    prepared = false
    output.finish()
  }

  /// Nobody is looking any more. The task keeps this mission alive until the drone is down.
  func leave() async {
    while (try? await close()) == nil { try? await Task.sleep(for: .milliseconds(500)) }
  }

  private func publish() {
    let now = clock()
    display.canLaunch = launchable(at: now)
    output.yield(MissionSnapshot(display))
  }

  private func refresh() async {
    let previous = display.flow.stage
    await heed()
    let now = clock()
    if display.flow.stage == .ready {
      // A yes also lasts a minute, and a guard takes one yes per flight: then start over.
      if let approvedAt, now - approvedAt > 55 { display.flow.link(.lost("expired")) }
      if now - shownAt > 30 { await show() }
    }
    display.flow.refresh(now: now)
    if let frame = display.picture, !DroneFlow.fresh(frame.time, at: now) {
      display.picture = nil
      display.body = nil
      publish()
    } else if display.flow.stage != previous || display.canLaunch {
      publish()
    }
  }

  /// The guard decides at its own 20 Hz, so its word is read, never predicted.
  private func heed() async {
    guard display.flow.stage.needsStop else { return }
    let status = await safety.status()
    let now = clock()
    if status.landed && display.flow.landed(now: now) {
      await finish()
    } else {
      display.flow.heed(landing: status.landing, needsHelp: status.needsHelp, now: now)
    }
  }

  private func finish() async {
    prepared = false
    display.log = log
    pending = nil
    settled()
    publish()
    if recordingRequested { Task { try? await safety.setRecording(false) } }
    if explored { display.checkpoint = try? await explorer.saved() }
    publish()
  }

  func receive(_ event: DroneEvent) async {
    switch event {
    case .link(let value):
      let flying = display.flow.stage.needsStop
      display.flow.link(value)
      if flying, case .lost = value { stop() }
      publish()
    case .telemetry(let t):
      // The guard sees every report, also the ones the screens have no use for.
      await safety.observe(t)
      guard display.flow.receive(t, now: clock()) else { return }
      if display.flow.stage == .stop && !cancelled.withLock({ $0 }) { stop() }
      if display.flow.stage.needsStop && t.motorsOn == true { _ = mark() }
      if t.flight == .flying && t.motorsOn == true && hasStarted
        && !recordingRequested && !cancelled.withLock({ $0 })
      {
        recordingRequested = true
        Task { try? await safety.setRecording(true) }
      }
      await heed()
      publish()
    case .video(let unit):
      guard prepared, !away.withLock({ $0 }), unit.receivedAt > lastVideo,
        DroneFlow.fresh(unit.receivedAt, at: clock()),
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

  /// One picture with everything measured from it, passed between async functions by reference.
  /// Swift 6.2 asks for 16 bytes too few when an async function keeps a four-wide Double vector
  /// (World, a pose's rotation) alive across an await. The last values in its frame then overwrite
  /// the next allocation. Keep such values in here or in synchronous helpers.
  private final class Observation: Sendable {
    let frame: CameraFrame
    let telemetry: Telemetry
    let pose: PoseEstimate
    let depth: DepthView?

    init(_ frame: CameraFrame, _ t: Telemetry, _ estimate: PoseEstimate, _ view: DepthView?) {
      self.frame = frame
      telemetry = t
      guard estimate.time == frame.time, estimate.usableLock, estimate.body?.sound == true
      else {
        pose = PoseEstimate(time: frame.time, state: .lost)
        depth = nil
        return
      }
      pose = estimate
      guard var view, view.usable, view.time == frame.time, view.camera == estimate.camera,
        view.lens == frame.lens
      else {
        depth = nil
        return
      }
      // The map only trusts depth that says how far off its camera may be.
      view.positionBound = max(view.positionBound ?? 0, estimate.positionBound(age: 0))
      depth = view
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

  /// The explorer's wish, by reference for the same reason as Observation.
  private final class Order: Sendable {
    let wish: FlightWish
    init(_ wish: FlightWish) { self.wish = wish }
  }

  private func ask(_ observation: Observation) async -> Order {
    guard !cancelled.withLock({ $0 }), observation.pose.state == .locked,
      observation.telemetry.flight == .flying
    else { return Order(FlightWish(phase: .hover)) }
    return Order(
      await explorer.wish(
        pose: observation.pose, telemetry: observation.telemetry, now: clock()))
  }

  private func guide(_ observation: Observation) async {
    guard prepared else { return }
    let space = await explorer.freeSpace()
    let home = await explorer.returnBudget()
    let order = await ask(observation)
    let now = clock()
    guard prepared, DroneFlow.fresh(observation.frame.time, at: now),
      DroneFlow.fresh(observation.telemetry.receivedAt, at: now)
    else { return }
    record(observation, phase: order.wish.phase, now: now)
    // After Stop the guard still needs the pose and the ground below, but no more wishes.
    await safety.steer(
      cancelled.withLock({ $0 }) ? FlightWish(phase: .hover) : order.wish, pose: observation.pose,
      at: observation.frame.time, space: space, home: home)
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
