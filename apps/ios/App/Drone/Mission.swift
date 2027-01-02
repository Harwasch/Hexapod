import DroneKit
import DroneMission
import Foundation
import Synchronization

protocol DroneDecoder: Sendable {
  /// Gets every picture in order, because each builds on the ones before it.
  func decode(_ unit: VideoUnit, lens: Lens) async throws -> DecodedPicture?
}

/// What the decoder keeps of a picture. Its pixels are copied only if somebody looks at them.
struct DecodedPicture: Sendable {
  let time: Double
  private let develop: @Sendable () -> CameraFrame?
  init(time: Double, develop: @escaping @Sendable () -> CameraFrame?) {
    (self.time, self.develop) = (time, develop)
  }
  init(_ frame: CameraFrame) { self.init(time: frame.time) { frame } }
  /// Off the flight's own actor.
  func frame() async -> CameraFrame? { develop() }
}

protocol DronePreview: Sendable {
  /// `path`: where the drone was measured on this leg, oldest first. `ahead`: where it is allowed to
  /// go next, if anywhere.
  func send(
    frame: CameraFrame, depth: DepthView?, pose: PoseEstimate,
    telemetry: Telemetry, leg: Int, path: [FlightSample], ahead: WayAhead?,
    board: FlightBoard?) async -> WebAnswer?
  /// What this phone has already decided. The server only hears of it.
  func decided(_ outcome: WebAnswer) async
  /// The last picture of a flight, on the ground, and whatever is still to be said about it.
  func landed(frame: CameraFrame, pose: PoseEstimate, telemetry: Telemetry, leg: Int) async
}

extension DronePreview {
  func landed(frame: CameraFrame, pose: PoseEstimate, telemetry: Telemetry, leg: Int) async {}
}

/// One short line a person can act on, for the few reasons of the guard that have one.
enum FlightNotice: String, Sendable {
  case window = "Close the window"
  case below = "Keep below clear"

  /// The guard does not name too strong a push at a doorway yet. Its case goes here.
  init?(_ decision: FlightGuardCore.Decision) {
    // Without a position (stale) or without pictures (silent) the drone hovers, and then comes down
    // where it is, like in any landing.
    guard !decision.landed,
      decision.landing || decision.reason == .stale || decision.reason == .silent
    else { return nil }
    self = .below
  }
}

/// When a line comes and goes. One episode is one line, however often the guard changes its mind.
struct NoticeLine: Sendable {
  private(set) var shown: FlightNotice?
  private var seen = -Double.infinity
  private var turned: Double?
  private var placed = false

  mutating func hear(_ status: GuardStatus, now: Double) {
    if status.landed {
      self = Self()
      return
    }
    // A position that was never there is not lost. Until the first one only a landing asks.
    placed = placed || status.placed
    var status = status
    if status.notice == .below && !status.landing && !placed { status.notice = nil }
    // One late picture is not a lost position, and one good one is not a recovery. A landing is
    // certain, so it is said at once.
    if (status.notice == .below) != (shown == .below), !status.landing {
      let since = turned ?? now
      turned = since
      if now - since < 0.5 { return }
    }
    turned = nil
    if let notice = status.notice {
      shown = notice
      seen = now
    } else if shown == .below || now - seen > 4 {
      // Pushes at a doorway come and go many times a second, so that line stays to be read.
      shown = nil
    }
  }
}

/// The guard's word on the flight. Nothing else may call a flight over.
struct GuardStatus: Sendable, Equatable {
  var notice: FlightNotice?
  var landing = false
  /// It is coming down, and does not only hover until somebody helps.
  var descends = false
  var help: FlightHelp?
  var landed = false
  /// The guard flies by a position it has accepted.
  var placed = false

  /// A landing hovers until the guard sends LAND. From then on it comes down, whatever is below.
  static func descends(_ decision: FlightGuardCore.Decision) -> Bool {
    decision.landing && decision.landSent
  }
}

/// Names the exact pixels of a picture. A camera or decoder that repeats one picture under new times
/// gives the same mark. One pixel one step brighter gives another.
enum PictureMark {
  /// Off the flight's own actor.
  static func read(_ frame: CameraFrame) async -> UInt64 { of(frame) }

  /// Eight pixels at a time. Each step is reversible, so a change within one group always shows.
  static func of(_ frame: CameraFrame) -> UInt64 {
    frame.luma.withUnsafeBytes { bytes in
      var mark: UInt64 = 0xcbf2_9ce4_8422_2325
      func add(_ word: UInt64) { mark = (mark ^ word) &* 0x100_0000_01b3 }
      let whole = bytes.count & ~7
      for at in stride(from: 0, to: whole, by: 8) {
        add(bytes.loadUnaligned(fromByteOffset: at, as: UInt64.self))
      }
      for at in whole..<bytes.count { add(UInt64(bytes[at])) }
      return mark
    }
  }
}

/// The explorer's own way home with its price, for one picture. Never to be used with another.
struct HomeQuote: Sendable, Equatable {
  let time: Double
  let points: [World]
  let travelSeconds, landingSeconds: Double
}

/// Everything the explorer says about one picture, as the guard gets it. By reference for the reason
/// given at Observation.
final class FlightOrder: Sendable {
  let wish: FlightWish
  let space: any FreeSpace
  let home: ReturnBudget
  let route: HomeQuote?
  init(_ wish: FlightWish, space: any FreeSpace, home: ReturnBudget, route: HomeQuote? = nil) {
    (self.wish, self.space, self.home, self.route) = (wish, space, home, route)
  }
  /// The explorer wants to come down. The guard would take that wish for the landing itself, so it
  /// gets this until a person has said that the ground is clear. The camera goes on looking down.
  var waiting: FlightOrder {
    FlightOrder(
      FlightWish(phase: .hover, gimbalPitch: wish.gimbalPitch), space: space, home: home,
      route: route)
  }
  /// After Stop the guard still needs the ground below and the way home, but no more wishes.
  var holding: FlightOrder {
    FlightOrder(FlightWish(phase: .hover), space: space, home: home)
  }
}

/// The explorer as a flight needs it, called like the simulators call it.
protocol FlightExplorer: DroneExploring {
  /// In one go: the map, then the wish, then the budget and the way home that came with the wish.
  /// Nil for `now` asks for no wish, and nothing in the explorer changes.
  func order(pose: PoseEstimate, telemetry: Telemetry, now: Double?) async -> FlightOrder
  /// What the guard made of the wish asked for at exactly `time`.
  func observeGuard(_ reason: FlightGuardCore.Reason, at time: Double, windAllowance: Double) async
  /// For the rest of this flight.
  func comeHome() async
}

protocol MissionGuard: Sendable {
  func previewMission(_ draft: Mission) async -> ShownMission?
  func confirmByPersonPress(
    _ shown: ShownMission, current: Mission, using controls: MissionControls
  ) async -> Mission?
  func withdrawArea(_ id: String) async
  /// Before the radio opens. Nil when the drone's adapter remembers no open flight.
  func claimUnresolvedFlight() async throws -> UnresolvedFlight?
  func confirmGroundByPersonPress(_ receipt: UnresolvedFlight) async throws
  func observe(_ sample: Telemetry) async
  func steer(_ order: FlightOrder, pose: PoseEstimate, at: Double, mark: UInt64) async
  /// Waits for the decision on the last `steer`. Nil when there is none.
  func verdict() async -> FlightGuardCore.Reason?
  func status() async -> GuardStatus
  /// One tap on "Clear to land?". It is used up by this one call.
  func landHere() async
  func launch() async throws
  func stop() async
  func land() async
  func setRecording(_ on: Bool) async throws
}

extension FlightGuard: MissionGuard {
  func launch() async throws { try await takeOff() }
  /// The one place that waits for the joined guard. `update` then also takes `pictureMark: mark` and
  /// `homeRoute:` from `order.route`.
  func steer(_ order: FlightOrder, pose: PoseEstimate, at: Double, mark: UInt64) {
    update(
      wish: order.wish, pose: pose, pictureAt: at, space: order.space, returnBudget: order.home)
  }
  /// The guard decides every 50 ms and doesn't say which update a decision was about. After a little
  /// more than that it is about the last one. A guard that says so needs no fixed wait here.
  func verdict() async -> FlightGuardCore.Reason? {
    try? await Task.sleep(for: .milliseconds(60))
    return decision?.reason
  }
  func status() -> GuardStatus {
    guard let decision else { return GuardStatus() }
    return GuardStatus(
      notice: FlightNotice(decision), landing: decision.landing,
      descends: GuardStatus.descends(decision),
      help: decision.helpReason.map(FlightHelp.init), landed: decision.landed,
      placed: decision.reason == .explorer)
  }
}

/// Where the drone goes next, from the wish the guard accepted last. Never a plan it refused.
struct WayAhead: Sendable, Equatable {
  /// Of the picture it was planned from.
  let time: Double
  /// Nearest first. The last one is the next spot.
  let points: [World]
  /// What the battery leaves for scanning before the way home. Nil on the way home.
  let secondsLeft: Double?

  // The app has a ScanProgress of its own, for the steps after a phone scan.
  init?(_ progress: DroneKit.ScanProgress, _ order: FlightOrder, time: Double) {
    guard progress.path.allSatisfy({ max(abs($0.x), abs($0.y), abs($0.z)) <= 2000 })
    else { return nil }
    self.time = time
    points = Array(progress.path.prefix(PreviewPacket.farthest))
    guard order.wish.phase != .goHome, case .seconds(let home) = order.home,
      let left = progress.secondsLeft, (home + left).isFinite
    else {
      secondsLeft = nil
      return
    }
    secondsLeft = max(0, left - home)
  }
}

struct MissionDisplay: Sendable {
  var flow: DroneFlow
  var progress = DroneKit.ScanProgress()
  var ahead: WayAhead?
  var picture: CameraFrame?
  var depth: DepthView?
  var body: Pose?
  var log = [FlightSample]()
  var checkpoint: Data?
  var canLaunch = false
  /// Where the drone may fly. Draw exactly this while Ready: the slide is the person's yes to it.
  var area: ShownMission?
  var offer: FlightOffer?
  /// Names of what the flight left out, and the plan for the next battery.
  var missing = [String]()
  /// Names of ground it saw and could not get into.
  var closed = [String]()
  /// "Clear to land?", while a tap on it would count.
  var clear: LandingQuestion?
  /// The yes to a door, while there is something to say about it.
  var door: DoorNote?
  /// After landing: where to carry the drone next.
  var leftOver = [LeftOver]()
  /// Said and felt once, when it comes up.
  var notice: FlightNotice?
  /// The same, except while the question about that ground is there.
  var line: FlightNotice? {
    notice == .below && clear != nil ? nil : notice
  }
  var next: FlightPlan?
  private(set) var asking: String?
  /// The words at the top. Under a question they stay while the position comes and goes.
  var title: String { asking ?? flow.title }
  mutating func settleTitle() {
    if clear == nil {
      asking = nil
    } else if asking == nil || flow.stage == .home || flow.stage.waitsForPerson {
      asking = flow.title
    }
  }
}

/// The newest display, handed to the screens as one reference instead of a copy of every field.
final class MissionSnapshot: Sendable {
  let display: MissionDisplay
  init(_ display: MissionDisplay) { self.display = display }
}

/// The first of two answers; the later one is dropped.
private final class FirstAnswer: Sendable {
  private enum State { case empty, waiting(CheckedContinuation<FlightOrder?, Never>), given(FlightOrder?), done }
  private let state = Mutex(State.empty)
  func give(_ order: FlightOrder?) {
    let waiter: CheckedContinuation<FlightOrder?, Never>? = state.withLock {
      switch $0 {
      case .empty: $0 = .given(order)
      case .waiting(let waiter):
        $0 = .done
        return waiter
      case .given, .done: break
      }
      return nil
    }
    waiter?.resume(returning: order)
  }
  func answer() async -> FlightOrder? {
    await withCheckedContinuation { waiter in
      let given: FlightOrder?? = state.withLock {
        if case .given(let order) = $0 {
          $0 = .done
          return .some(order)
        }
        $0 = .waiting(waiter)
        return nil
      }
      if let given { waiter.resume(returning: given) }
    }
  }
}

/// One actor per battery. Incoming telemetry bypasses decoding, tracking and networking.
/// Stop has its own path directly to the guard, including while the launch ACK is suspended.
actor DroneMission {
  private let aircraft: any Drone
  private let safety: any MissionGuard
  private let tracking: any DroneTracking
  private let explorer: any FlightExplorer
  private let decoder: any DroneDecoder
  private let preview: (any DronePreview)?
  private let clock: @Sendable () -> Double
  private let journal: FlightJournal?
  /// A person's permission to fly. Only `slide` uses it.
  private let controls: MissionControls?
  private let ceiling: Double
  private var plan: FlightPlan?
  /// What `place` was given, for the start after the person's yes.
  private var ground: Ground?
  private var pad: World?
  /// The newest picture with everything known about it.
  private var latest: Observation?
  private let advisor: (any MissionAdvisor)?
  private let map: (@Sendable () async -> (any MissionMap & Sendable)?)?
  private let watch: AreaWatch
  private let doors: (any DoorWatch)?
  private var looking = false
  private var sinceDoor = -Double.infinity
  /// Passages the web has been told about.
  private var passed = Set<String>()
  private var outbox: Task<Void, Never>?
  private var areas = [FoundArea]()
  private var closedOff = [FoundArea]()
  private var notice = NoticeLine()
  private var talk: FlightTalk?
  /// The mission as the guard holds it, with every area it was asked to add.
  private var approved: Mission?
  private var exploring: Mission?
  private var asked: FlightBoard.Question?
  private var spent: String?
  private var receipt: UnresolvedFlight?
  private var surveying: Task<Void, Never>?
  private var shownAt = -Double.infinity
  private var approvedAt: Double?
  private let cancelled = Mutex(false)
  /// Every press of Stop, counted at the press: it takes back the question that was open.
  private let stops = Mutex(0)
  private var landing = LandingCheck()
  /// When the explorer last wanted to come down. It asks for that on and off while over the pad.
  private var wantedDown = -Double.infinity
  /// The guard is coming down, whoever wanted it.
  private var guardLands = false
  /// A person's yes has gone to the guard. Then it may still need another.
  private var approvedLanding = false
  /// iOS stops the video decoder off screen, so pictures from then on prove nothing.
  private let away = Mutex(false)
  private let output: AsyncStream<MissionSnapshot>.Continuation
  nonisolated let displays: AsyncStream<MissionSnapshot>
  nonisolated let profile: DroneProfile
  private var display: MissionDisplay
  private var watching: Task<Void, Never>?
  private var updates: Task<Void, Never>?
  private var prepared = false
  /// Waiting for the decoder.
  private var units = PictureQueue()
  private var decoding = false
  /// The newest decoded picture, waiting for the tracker.
  private var newest: Arrival?
  /// The reports of the last second.
  private var reports = [Telemetry]()
  /// The newest picture given to the tracker, with its report.
  private var tracked: Arrival?
  private var busy = false
  private var sending = false
  private var recordingRequested = false
  private var lastLock = -Double.infinity
  /// The newest picture that had its place, also after the place was lost again.
  private var lastSure = -Double.infinity
  private var lastPreview = -Double.infinity
  private var hasStarted = false
  private var explored = false
  private var marked = false
  private var ended = false
  private var closed = false
  private var log = [FlightSample]()

  init(
    aircraft: any Drone, tracking: any DroneTracking, explorer: any FlightExplorer,
    decoder: any DroneDecoder, preview: (any DronePreview)? = nil, flow: DroneFlow,
    journal: FlightJournal? = nil, ceiling: Double? = nil, advisor: (any MissionAdvisor)? = nil,
    map: (@Sendable () async -> (any MissionMap & Sendable)?)? = nil,
    doors: (any DoorWatch)? = nil,
    clock: @escaping @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime },
    guardFactory: @Sendable (any Drone, MissionControls?) -> any MissionGuard = {
      FlightGuard.app(drone: $0, controls: $1)
    }
  ) {
    self.aircraft = aircraft
    profile = aircraft.profile
    watch = AreaWatch(aircraft.profile)
    // Without a measured room the guard can only land.
    controls = ceiling.map(MissionControls.app)
    self.ceiling = ceiling ?? -.infinity
    safety = guardFactory(aircraft, controls)
    self.tracking = tracking
    self.explorer = explorer
    self.decoder = decoder
    self.preview = preview
    self.advisor = advisor
    self.map = map
    self.doors = doors
    self.clock = clock
    // A simulated drone does not outlive the app.
    self.journal = journal ?? (aircraft.profile.simulated ? nil : .device)
    display = MissionDisplay(flow: flow)
    (displays, output) = AsyncStream.makeStream(bufferingPolicy: .bufferingNewest(1))
  }

  func connect() {
    guard watching == nil, !hasStarted, !closed else { return }
    let landing = display.flow.stage.needsStop
    if !landing { display.flow.pair() }
    publish()
    watching = Task { [weak self, aircraft] in
      // The guard gives out an old flight's receipt only before it starts on that landing.
      await self?.claim()
      if landing { self?.stop() }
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

  /// The adapter keeps its own record of an open flight. Without its receipt nobody could close it.
  private func claim() async {
    guard display.flow.stage == .unresolved else { return }
    receipt = try? await safety.claimUnresolvedFlight()
  }

  /// The stream is over. An adapter that gives up while its drone may still fly is asked again.
  private func dropped() async -> Bool {
    await receive(.link(.lost("closed")))
    ended = !display.flow.stage.needsStop
    return !ended
  }

  func place(scan: SpinScan, space: ScanSpace, plan: FlightPlan) async throws {
    guard display.flow.stage == .place, !prepared, scan.launch.sound else {
      throw DroneFailure.notConnected
    }
    let ground = Ground(scan, space)
    try await track(ground)
    // Only to know the ground below and the air above before anyone has said yes.
    try await explore(ground, resume: nil)
    guard display.flow.stage == .place else { throw DroneFailure.notConnected }
    prepared = true
    self.plan = plan
    self.ground = ground
    display.flow.placed()
    await show()
    publish()
  }

  /// By reference, and one call per async function, for the reason given at Observation.
  private final class Ground: Sendable {
    let scan: SpinScan
    let space: ScanSpace
    init(_ scan: SpinScan, _ space: ScanSpace) { (self.scan, self.space) = (scan, space) }
  }
  private func track(_ ground: Ground) async throws {
    try await tracking.begin(scan: ground.scan, profile: profile)
  }
  private func explore(_ ground: Ground, resume: Data?) async throws {
    try await explorer.begin(
      scan: ground.scan, space: ground.space, profile: profile, resume: resume)
  }

  /// A later battery may only continue the scan if the mission names every take-off spot.
  private var draft: Mission? {
    guard var plan, let ground else { return nil }
    guard !plan.launches.isEmpty || display.flow.resume != nil else { return plan.draft }
    guard let pad else { return nil }
    plan.launches += [ground.scan.launch.position, pad]
    return plan.draft
  }

  /// The guard forgets what it showed after a minute, so the same outline is presented again.
  private func show() async {
    guard display.flow.stage == .ready, approvedAt == nil else { return }
    pad = latest?.body
    guard let draft else { return }
    shownAt = clock()
    let area = await safety.previewMission(draft)
    if approvedAt == nil { display.area = area }
  }

  /// `shown` is the outline that was on the screen under the person's finger.
  private func approve(_ shown: ShownMission?) async -> Bool {
    if approvedAt != nil { return true }
    guard let shown, shown === display.area, let draft, let controls else { return false }
    let now = clock()
    guard
      let mission = await safety.confirmByPersonPress(shown, current: draft, using: controls)
    else {
      await show()
      publish()
      return false
    }
    approvedAt = now
    approved = mission
    talk = FlightTalk(
      mission, profile,
      property: plan?.site.held.filter { $0.source == .parcel } ?? [], doors: doors != nil,
      asked: plan?.asked ?? [], offered: plan?.offered ?? [])
    return true
  }

  /// The explorer plans its flight from the confirmed mission, so it starts again with it.
  private func begin() async -> Bool {
    guard let mission = approved, let ground else { return false }
    if explored { return true }
    let resume = display.flow.resume
    do {
      try await explorer.configure(
        mission: mission, aircraftCeiling: ceiling, legalCeiling: ceiling)
      do {
        try await explore(ground, resume: resume)
      } catch where resume != nil {
        // Better to scan something twice than not to fly.
        try await explore(ground, resume: nil)
      }
    } catch { return false }
    explored = true
    exploring = mission
    return true
  }

  /// The guard judges a take-off by the explorer's space, so it needs the new one first.
  private func refreshSpace() async {
    let old = latest
    for _ in 0..<20 where latest === old { try? await Task.sleep(for: .milliseconds(50)) }
    guard let latest, DroneFlow.fresh(latest.frame.time, at: clock()) else { return }
    guard let order = await plan(latest, asked: nil) else { return }
    await steer(latest, order)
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

  /// One late picture doesn't undo what the person just did. A drone that is really gone gets no wait.
  private func settles() async -> Bool {
    for _ in 0..<40 {
      let now = clock()
      if launchable(at: now) { return true }
      guard prepared, !hasStarted, !cancelled.withLock({ $0 }), display.flow.stage == .ready,
        now - lastSure < 2, !Task.isCancelled else { return false }
      try? await Task.sleep(for: .milliseconds(50))
    }
    return launchable(at: clock())
  }

  @discardableResult func slide(_ fraction: Double, shown: ShownMission?) async -> Bool {
    guard await settles(), (0.94...1).contains(fraction), await approve(shown),
      await begin()
    else { return false }
    await refreshSpace()
    // Everything again: the approval took time, and Stop may have come in between.
    guard await settles() else { return false }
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
      try await launch()
      survey()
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

  /// The guard wants the drone to know its place for a fifth of a second on end, which "Ready" and
  /// the slide may fall just short of. Such a no was never sent to the drone, so it is asked again.
  private func launch() async throws {
    for _ in 0..<40 {
      do { return try await safety.launch() } catch DroneFailure.refused(let why)
        where why == "\(FlightGuardCore.Reason.locked)" || why == "\(FlightGuardCore.Reason.stale)"
      {
        try? await Task.sleep(for: .milliseconds(50))
        // Stop came in between.
        guard !cancelled.withLock({ $0 }) else { throw DroneFailure.refused(why) }
      }
    }
    try await safety.launch()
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
    stops.withLock { $0 += 1 }
    cancelled.withLock { $0 = true }
    if background { away.withLock { $0 = true } }
    Task.detached(priority: .high) { [safety] in
      if background { await safety.land() } else { await safety.stop() }
    }
    Task { await markStopped() }
  }

  // MARK: Pause and Come home

  /// Both are wishes like the explorer's own: they end the exploring, and the guard goes on deciding
  /// every move, the reserve and any landing. Neither takes back a Stop or a landing.
  func pause() {
    display.flow.pause()
    publish()
  }

  func carryOn() {
    display.flow.carryOn()
    publish()
  }

  /// There is no way back to scanning: on the way home the route and the battery are only good for
  /// that. False while the drone can't be asked.
  @discardableResult func comeHome() async -> Bool {
    guard !cancelled.withLock({ $0 }), display.flow.mayComeHome else { return false }
    display.flow.carryOn()
    await explorer.comeHome()
    publish()
    return true
  }

  /// A pause is over while there is still time for a calm way home. Without a known way the battery
  /// alone counts.
  private func pausedTooLong(_ home: ReturnBudget) -> Bool {
    guard let percent = display.flow.telemetry?.batteryPercent, percent.isFinite else { return true }
    var left = percent - 20
    if case .seconds(let seconds) = home, seconds.isFinite, seconds >= 0 {
      left -= 100 * seconds / max(1, profile.flightSeconds)
    }
    return left * profile.flightSeconds / 100 <= 45
  }

  /// The app is on screen again. The landing goes on, now with pictures of the ground.
  nonisolated func resume() { away.withLock { $0 = false } }

  // MARK: Clear to land?

  /// The one way a person's word on the ground gets to the guard. `question` is the one that was on
  /// the screen under the finger, `pressed` the moment of the tap on this mission's clock.
  @discardableResult func clearToLand(
    _ question: LandingQuestion, pressed: Double
  ) async -> LandingCheck.Tap {
    let tap = accepts(question, pressed)
    if tap == .counts { approve() }
    publish()
    if tap == .counts { await safety.landHere() }
    return tap
  }

  private func approve() {
    approvedLanding = true
    cancelled.withLock { $0 = true }
  }

  /// A held tap, now that the drone is known to be where the person looked.
  private func landHeld(_ presses: Int) async {
    guard stops.withLock({ $0 }) == presses else { return }
    await safety.landHere()
  }

  func waitToLand(_ question: LandingQuestion) {
    landing.wait(question, now: clock())
    publish()
  }

  private func accepts(_ question: LandingQuestion, _ pressed: Double) -> LandingCheck.Tap {
    let now = clock()
    let seen = sight(now)
    return landing.clear(question, pressed: pressed, seen, now: now)
  }

  private func sight(_ now: Double) -> LandingCheck.Sight {
    let t = display.flow.telemetry
    let heard = t.map { DroneFlow.fresh($0.receivedAt, at: now) } == true
    let finished = hasStarted && !cancelled.withLock { $0 }
      && t?.flight == .flying && now - wantedDown <= 3
    // A drone that hangs low and asks by itself waits for a person, whoever began the landing.
    let low = t?.confirmationRequestedAt.map { DroneFlow.fresh($0, at: now) } == true
    return LandingCheck.Sight(
      finished: heard && finished, waits: heard && display.flow.stage.waitsForPerson,
      landing: guardLands && !approvedLanding && !low, ended: !display.flow.stage.needsStop || away.withLock { $0 },
      low: low,
      place: latest.flatMap { DroneFlow.fresh($0.frame.time, at: now) ? $0.body : nil },
      placedAt: latest?.frame.time ?? .infinity, stops: stops.withLock { $0 })
  }

  /// Whether the screen has to change.
  private func lookDown(_ now: Double) -> Bool {
    let seen = sight(now)
    if landing.look(seen, now: now) {
      approve()
      let presses = seen.stops
      Task { await landHeld(presses) }
    }
    return display.clear != landing.question
  }

  /// For a drone that cannot answer any more. Someone has seen it on the ground.
  @discardableResult func confirmGround() async -> Bool {
    guard [.reconnecting, .unresolved].contains(display.flow.stage) else { return false }
    if let receipt {
      // Refused while the drone still answers: then its own word on the landing counts.
      guard (try? await safety.confirmGroundByPersonPress(receipt)) != nil else { return false }
      self.receipt = nil
    }
    guard display.flow.grounded() else { return false }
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
    surveying?.cancel()
    watching?.cancel()
    prepared = false
    output.finish()
  }

  /// Nobody is looking any more. The task keeps this mission alive until the drone is down.
  func leave() async {
    while (try? await close()) == nil { try? await Task.sleep(for: .milliseconds(500)) }
  }

  /// A refusal, a pause, a lost position or a landing takes the way ahead away.
  private func goesOn(_ now: Double) -> Bool {
    display.flow.goesOn && display.ahead.map { DroneFlow.fresh($0.time, at: now) } == true
  }

  private func publish() {
    let now = clock()
    // A question asked in flight ends with the flight.
    if display.offer?.shown != nil && !flying {
      display.offer = nil
      asked = nil
    }
    display.canLaunch = launchable(at: now)
    if display.ahead != nil && !goesOn(now) { display.ahead = nil }
    if lookDown(now) { display.clear = landing.question }
    display.settleTitle()
    display.notice = notice.shown
    // What became of a door has no place over a landing.
    if display.door != nil && !flying { display.door = nil }
    output.yield(MissionSnapshot(display))
  }

  private func refresh() async {
    let previous = display.flow.stage
    await heed()
    let now = clock()
    if display.flow.stage == .ready {
      // A yes also lasts a minute, and a guard takes one yes per flight: then start over.
      if let approvedAt, now - approvedAt > 55 { display.flow.link(.lost("expired")) }
      if now - shownAt > 30 || (display.area == nil && latest != nil) { await show() }
    }
    display.flow.refresh(now: now)
    if let frame = display.picture, !DroneFlow.fresh(frame.time, at: now) {
      display.picture = nil
      display.body = nil
      publish()
    } else if display.flow.stage != previous || display.notice != notice.shown || display.canLaunch
      || (display.ahead != nil && !goesOn(now)) || lookDown(now)
    {
      publish()
    }
  }

  /// The guard decides at its own 20 Hz, so its word is read, never predicted.
  private func heed() async {
    guard display.flow.stage.needsStop else { return }
    let status = await safety.status()
    let now = clock()
    // A Stop that hovered comes down at the reserve, and keeps its name. Then the drone says it.
    guardLands =
      status.descends || (status.landing && display.flow.telemetry?.flight == .landing)
    notice.hear(status, now: now)
    if status.landed && display.flow.landed(now: now) {
      await finish()
    } else {
      display.flow.heed(landing: status.landing, help: status.help, now: now)
    }
  }

  private func finish() async {
    prepared = false
    // A person may have said that the drone is down, not the guard.
    notice = NoticeLine()
    display.log = log
    units.clear()
    newest = nil
    settled()
    publish()
    if recordingRequested { Task { try? await safety.setRecording(false) } }
    if explored { display.checkpoint = try? await explorer.saved() }
    await survey(once: display.flow.stage)
    publish()
    sayGoodbye()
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
      reports.removeAll { $0.receivedAt < t.receivedAt - 1 }
      reports.append(t)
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
      // An old picture is still decoded, for the ones after it.
      guard prepared, !away.withLock({ $0 }), unit.receivedAt >= 0, unit.receivedAt <= clock(),
        !unit.annexB.isEmpty, unit.annexB.count <= 8 * 1024 * 1024
      else { return units.skip() }
      units.add(unit)
      if !decoding {
        decoding = true
        Task { await decode() }
      }
    }
  }

  /// One picture with everything measured from it, passed between async functions by reference.
  /// Swift 6.2 asks for 16 bytes too few when an async function keeps a four-wide Double vector
  /// (World, a pose's rotation) alive across an await. The last values in its frame then overwrite
  /// the next allocation. Keep such values in here or in synchronous helpers.
  private final class Observation: Sendable {
    let frame: CameraFrame
    let mark: UInt64
    let telemetry: Telemetry
    let pose: PoseEstimate
    let depth: DepthView?
    var body: World? { pose.state == .locked ? pose.body?.position : nil }

    init(
      _ frame: CameraFrame, _ mark: UInt64, _ arrival: Arrival, _ estimate: PoseEstimate,
      _ view: DepthView?
    ) {
      self.frame = frame
      self.mark = mark
      telemetry = arrival.report ?? Telemetry(receivedAt: -.infinity, flight: .unknown)
      guard estimate.time == frame.time, estimate.usableLock, estimate.body?.sound == true
      else {
        pose = PoseEstimate(time: frame.time, state: .lost)
        depth = nil
        return
      }
      pose = estimate
      // A broad fix may steer, but what it sees is no proof for the map.
      guard var view, view.usable, view.time == frame.time, view.camera == estimate.camera,
        view.lens == frame.lens, estimate.source == .camera, estimate.positionBound(age: 0) < 0.3
      else {
        depth = nil
        return
      }
      // The map only trusts depth that says how far off its camera may be.
      view.positionBound = max(view.positionBound ?? 0, estimate.positionBound(age: 0))
      depth = view
    }
  }

  /// A picture with the newest report from before it. The tracker throws away the speed in a report
  /// that came after the picture, or that it has had before, and on the ground it then loses its
  /// position.
  private final class Arrival: Sendable {
    let picture: DecodedPicture
    let report: Telemetry?
    init(_ picture: DecodedPicture, _ report: Telemetry?) {
      (self.picture, self.report) = (picture, report)
    }
    /// Without reports the pictures go on ten times a second.
    func repeats(_ last: Arrival) -> Bool {
      picture.time <= last.picture.time
        || report?.receivedAt == last.report?.receivedAt && picture.time - last.picture.time < 0.1
    }
  }

  /// A picture is handed over only when the next one begins, and reports overtake it on the way.
  private func report(before time: Double) -> Telemetry? {
    reports.last { $0.receivedAt <= time }
  }

  /// Every picture, in the order of the stream, whatever the tracker is doing: the next ones build on
  /// it. Only the tracker leaves pictures out.
  private func decode() async {
    defer { decoding = false }
    while prepared, let unit = units.next() {
      guard let picture = try? await decoder.decode(unit, lens: profile.lens),
        picture.time == unit.receivedAt,
        // One that waited for a lost packet can carry a later time than the one after it.
        picture.time > (newest ?? tracked)?.picture.time ?? -.infinity
      else { continue }
      newest = Arrival(picture, report(before: picture.time))
      if !busy {
        busy = true
        Task { await drain() }
      }
    }
  }

  /// The explorer hasn't answered yet.
  private var thinking = false
  /// The last order, without its movement.
  private var held: FlightOrder?

  private func drain() async {
    defer { busy = false }
    while let arrival = newest, prepared {
      newest = nil
      let time = arrival.picture.time
      // The next picture is only a moment away, and by then there is a new report.
      if let tracked, arrival.repeats(tracked) { continue }
      guard arrival.report != nil, DroneFlow.fresh(time, at: clock()),
        let frame = await arrival.picture.frame(), frame.usable,
        frame.time == time, frame.lens == profile.lens,
        prepared, DroneFlow.fresh(time, at: clock())
      else { continue }
      display.picture = frame
      tracked = arrival
      let observation = await track(frame, arrival)
      guard prepared, DroneFlow.fresh(frame.time, at: clock()) else { continue }
      if let depth = observation.depth {
        if !thinking { await explorer.observe(depth) }
        display.depth = depth
      }
      await guide(observation)
    }
  }

  private func steer(_ observation: Observation, _ order: FlightOrder) async {
    await safety.steer(
      order, pose: observation.pose, at: observation.frame.time, mark: observation.mark)
  }

  private func track(_ frame: CameraFrame, _ arrival: Arrival) async -> Observation {
    let mark = await PictureMark.read(frame)
    let pose = await tracking.track(frame, telemetry: arrival.report)
    return Observation(frame, mark, arrival, pose, await tracking.takeDepth())
  }

  /// Nil when it takes longer than a picture may wait. Planning a whole room can take seconds, and the
  /// guard would take the missing pictures for a lost position. The answer then comes too late to be
  /// flown: it began where the drone no longer is.
  private func plan(_ observation: Observation, asked: Double?) async -> FlightOrder? {
    thinking = true
    let box = FirstAnswer()
    Task {
      let order = await explorer.order(
        pose: observation.pose, telemetry: observation.telemetry, now: asked)
      thinking = false
      box.give(order)
    }
    let patience = Task {
      try await Task.sleep(for: .milliseconds(200))
      box.give(nil)
    }
    defer { patience.cancel() }
    return await box.answer()
  }

  /// Keep the place by every new picture while the explorer is still planning.
  private func wait(_ observation: Observation) async {
    guard let held, DroneFlow.fresh(observation.frame.time, at: clock()) else { return }
    latest = observation
    record(observation, phase: .hover, now: clock())
    await steer(observation, held)
    sendPreview(observation, now: clock())
    publish()
  }

  /// The same calls in the same order as the simulated flights in tools/drone/e2e.
  private func guide(_ observation: Observation) async {
    guard prepared else { return }
    if thinking { return await wait(observation) }
    // A paused explorer isn't asked, so it doesn't take the wait for a place it can't reach.
    let asking = !cancelled.withLock({ $0 }) && !display.flow.paused
      && observation.pose.state == .locked && observation.telemetry.flight == .flying
    let asked = asking ? clock() : nil
    guard let order = await plan(observation, asked: asked) else { return await wait(observation) }
    held = order.holding
    let now = clock()
    guard prepared, DroneFlow.fresh(observation.frame.time, at: now),
      DroneFlow.fresh(observation.telemetry.receivedAt, at: now)
    else { return }
    latest = observation
    let down = order.wish.phase == .land || order.wish.phase == .done
    if down { wantedDown = now }
    // Over the pad it is still on its way home, until the landing begins.
    record(observation, phase: down ? .goHome : order.wish.phase, now: now)
    let stopped = cancelled.withLock { $0 }
    let paused = display.flow.paused
    await steer(observation, stopped || paused ? order.holding : down ? order.waiting : order)
    if paused && !stopped && pausedTooLong(order.home) { await comeHome() }
    sendPreview(observation, now: now)
    let progress = await explorer.progress()
    if (0...1).contains(progress.coverage) { display.progress = progress }
    publish()
    // The next picture waits for this, or the explorer would be asked again before it heard the answer.
    guard let asked, !stopped, let reason = await safety.verdict() else { return }
    // No guard spends a lower wind reading on a real drone, so the explorer gets none either.
    await explorer.observeGuard(reason, at: asked, windAllowance: profile.wind)
    guard reason == .explorer else { return }
    display.ahead = WayAhead(progress, order, time: observation.frame.time)
    publish()
  }

  private func record(_ observation: Observation, phase: FlightWish.Phase, now: Double) {
    let pose = observation.pose
    let frame = observation.frame
    lastLock = pose.state == .locked ? frame.time : -.infinity
    if pose.state == .locked { lastSure = frame.time }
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

  /// A door's question goes out with the very picture it was seen in, so looking comes first and
  /// then that same picture is sent.
  private func sendPreview(_ observation: Observation, now: Double) {
    guard hasStarted, !looking, preview != nil || doors != nil,
      now - lastPreview >= (doors == nil ? 1 : 1.2), doors != nil || !sending
    else { return }
    lastPreview = now
    guard doors != nil else { return send(observation) }
    looking = true
    Task {
      await look(observation)
      looking = false
      send(observation)
    }
  }

  private func send(_ observation: Observation) {
    // Too slow a connection for this picture: then its question stays on the phone.
    guard let preview, !sending else { return }
    sending = true
    let leg = display.flow.leg
    let board = talk.map { FlightBoard($0, areas: areas, question: asked) }
    let path = Array(log.suffix(PreviewPacket.reach).filter { $0.leg == leg })
    let ahead = goesOn(clock()) ? display.ahead : nil
    Task {
      let answer = await preview.send(
        frame: observation.frame, depth: observation.depth, pose: observation.pose,
        telemetry: observation.telemetry, leg: leg, path: path,
        ahead: ahead, board: board)
      sending = false
      if let answer, answer.leg == leg {
        await self.answer(
          MissionAnswer(questionID: answer.questionId, choice: answer.choice), seen: answer.shown,
          pictureMs: answer.pictureMs)
      }
    }
  }

  // MARK: Questions in flight

  /// Slow and separate: no flight decision ever waits for any of this.
  private func survey() {
    guard surveying == nil else { return }
    surveying = Task { [weak self] in
      while !Task.isCancelled {
        guard let self else { return }
        await self.survey(once: nil)
        try? await Task.sleep(for: .seconds(1))
      }
    }
  }

  private func survey(once ended: DroneStage?) async {
    guard let mission = talk?.guide.mission else { return }
    if let map = await map?() {
      let found = await watch.look(map, mission: mission)
      // An answer may have come in meanwhile. Then these are areas of an older mission.
      if talk?.guide.mission == mission { (areas, closedOff) = (found.areas, found.closed) }
    }
    let home = await explorer.returnBudget()
    for request in advance(ended ?? talking, home) { consult(request) }
    await present()
    await follow()
    await redirect()
  }

  /// The stage as the questions see it. None comes up while the guard lands, but after one that ended
  /// in flight they go on.
  private var talking: DroneStage { display.flow.mayFlyOn ? .held : display.flow.stage }

  /// Not in `survey`: a guide holds doors, whose places may not live across an await.
  private func advance(_ stage: DroneStage, _ home: ReturnBudget) -> [MissionGuide.Request] {
    guard talk != nil else { return [] }
    let now = clock()
    let asking = advisor != nil && !cancelled.withLock { $0 }
    let requests =
      talk?.update(stage, areas: areas, battery: spare(home), now: now, online: asking) ?? []
    talk?.tick(stage, now: now)
    if let latest { talk?.passed(latest.pose, now: now) }
    if display.door?.fits == false, now - sinceDoor >= 5 { display.door = nil }
    return requests
  }

  // MARK: Doors

  private func look(_ observation: Observation) async {
    guard let doors, let frame = doorFrame(observation) else { return }
    let views = await doors.look(frame)
    guard flying else { return }
    talk?.see(views, talking, now: clock())
    await present()
  }

  /// Nothing is looked for without a measured depth and floor, or while a question is open.
  private func doorFrame(_ observation: Observation) -> DoorFrame? {
    guard flying, let talk, talk.guide.question == nil, !talk.guide.muted,
      observation.pose.state == .locked, let depth = observation.depth, let ground
    else { return nil }
    return DoorFrame(
      depth, observation.frame, talk.guide.mission, floor: ground.space.floor,
      profile: profile, now: clock())
  }

  /// A yes says that a person wants that room. Whether the drone gets in is measured, and only the
  /// guard lets it move. Until then, and after a refusal, the scan of this room goes on.
  private func answerDoor(
    _ answer: MissionAnswer, _ offer: FlightOffer, _ door: DoorOffer, seen: AreaProposal
  ) async -> Bool {
    let id = answer.questionID
    guard flying,
      talk?.answerDoor(answer, shown: seen, pictureMs: door.pictureMs, now: clock()) == true
    else { return false }
    spent = id
    display.offer = nil
    asked = nil
    tell(
      WebAnswer(
        leg: display.flow.leg, questionId: id, choice: answer.choice, shown: seen,
        pictureMs: door.pictureMs))
    guard answer.choice == .scan else {
      publish()
      return true
    }
    guard let shown = offer.shown, talk?.fits(seen) == true else {
      await refuse(id)
      return true
    }
    display.door = DoorNote(kind: door.kind)
    publish()
    guard let approved, let controls,
      let mission = await safety.confirmByPersonPress(
        shown, current: approved.proposingAddition(seen), using: controls)
    else {
      await refuse(id)
      return true
    }
    self.approved = mission
    // Stop or a landing may have come in while the guard answered.
    guard flying, talk?.install(id, mission, now: clock()) == true else {
      await safety.withdrawArea(seen.id)
      await refuse(id)
      return true
    }
    await redirect()
    publish()
    return true
  }

  /// Out again, for the rest of this flight. During a landing nothing was tried, so it is only left
  /// over.
  private func refuse(_ id: String) async {
    guard flying, let request = talk?.request(id), talk?.cannotFit(id) == true else {
      publish()
      return
    }
    display.door = DoorNote(kind: request.kind, fits: false)
    sinceDoor = clock()
    publish()
    if approved?.mayFly.contains(where: { $0.id == request.area.id }) == true {
      await safety.withdrawArea(request.area.id)
    }
    report()
    await redirect()
  }

  private func follow() async {
    guard doors != nil else { return }
    if talk?.waiting == true, let explorer = explorer as? any OpeningRefusals {
      let areas = await explorer.refusedOpenings
      for id in talk?.refused(areas) ?? [] { await refuse(id) }
    }
    if talk?.waiting != true, display.door?.fits == true { display.door = nil }
    report()
  }

  private func report() {
    for passage in talk?.passages(leg: display.flow.leg) ?? []
    where passed.insert(passage.questionId).inserted { tell(passage) }
  }

  /// One after the other: the web may hear how a yes ended only after the yes.
  private func tell(_ outcome: WebAnswer) {
    guard let preview else { return }
    let before = outbox
    outbox = Task {
      await before?.value
      await preview.decided(outcome)
    }
  }

  private func sayGoodbye() {
    guard doors != nil, let preview, let latest, let t = display.flow.telemetry else { return }
    let leg = display.flow.leg
    let before = outbox
    outbox = Task {
      await before?.value
      await preview.landed(frame: latest.frame, pose: latest.pose, telemetry: t, leg: leg)
    }
  }

  /// Battery left for scanning: without the reserve and the way home the guard insists on.
  private func spare(_ home: ReturnBudget) -> Double {
    guard case .seconds(let seconds) = home, seconds.isFinite, seconds >= 0,
      let percent = display.flow.telemetry?.batteryPercent, percent.isFinite
    else { return 0 }
    return min(100, max(0, percent - 20 - 100 * seconds / max(1, profile.flightSeconds)))
  }

  private func consult(_ request: MissionGuide.Request) {
    guard let advisor, let mission = talk?.guide.mission else { return }
    let picture = display.picture
    Task {
      let data = await advisor.advise(request, mission: mission, picture: picture)
      talk?.receive(data, for: request.id, now: clock())
      await present()
      await redirect()
    }
  }

  /// Put up the guide's question once the guard has its own preview of that exact outline.
  private func present() async {
    let question = talk?.guide.question
    guard question?.id != display.offer?.question.id, question == nil || question?.id != spent
    else { return }
    display.offer = nil
    asked = nil
    defer { publish() }
    guard let question, let approved else { return }
    let landed = display.flow.stage.step == 5
    // An area the guard took back stays in its own mission, so nothing can be added to it any more.
    guard landed || (flying && approved == talk?.guide.mission) else { return }
    var shown: ShownMission?
    if !landed {
      shown = await safety.previewMission(approved.proposingAddition(question.target.area))
      // Without the guard's preview a yes could not count, so nobody is asked yet.
      guard shown != nil else { return }
    }
    guard talk?.guide.question?.id == question.id else { return }
    let door = talk?.door
    display.offer = FlightOffer(
      question: question, shown: shown, picture: door?.picture ?? display.picture,
      door: door?.offer)
    guard !landed else { return }
    let left = min(28, max(0, 30 - (clock() - question.askedAt)))
    asked = FlightBoard.Question(
      id: question.id, target: question.target.id,
      batteryPercent: question.target.batteryPercent,
      expiresAt: Date(timeIntervalSinceNow: left).ISO8601Format(),
      opening: door?.offer.kind.rawValue, pictureMs: door?.offer.pictureMs)
  }

  /// One press, from the phone, by voice or from the owner's web page. `seen` is the outline that was
  /// in front of the person. The first answer takes the question away, so there is no second.
  /// `pictureMs` names the picture of a door that was with it.
  @discardableResult func answer(
    _ answer: MissionAnswer, seen: AreaProposal, pictureMs: Int? = nil
  ) async -> Bool {
    guard let offer = display.offer, offer.question.id == answer.questionID,
      talk?.guide.question?.id == answer.questionID, offer.question.target.area == seen,
      offer.door?.pictureMs == pictureMs
    else { return false }
    if let door = offer.door { return await answerDoor(answer, offer, door, seen: seen) }
    // A yes the guard refuses is used up too. The guide asks again on the ground, as a new question.
    spent = answer.questionID
    display.offer = nil
    asked = nil
    publish()
    let landed = display.flow.stage.step == 5
    guard landed == (offer.shown == nil) else { return false }
    if answer.choice == .scan, let shown = offer.shown {
      guard flying, let approved, let controls,
        let mission = await safety.confirmByPersonPress(
          shown, current: approved.proposingAddition(seen), using: controls)
      else { return false }
      self.approved = mission
      // Stop, a landing or a changed map may have come in while the guard answered.
      guard flying, talk?.press(answer, confirmed: mission, now: clock()) == true else {
        await safety.withdrawArea(seen.id)
        return false
      }
    } else if talk?.press(answer, now: clock()) != true {
      return false
    }
    if landed {
      summarise()
    } else {
      tell(
        WebAnswer(
          leg: display.flow.leg, questionId: answer.questionID, choice: answer.choice, shown: seen))
    }
    await redirect()
    publish()
    return true
  }

  private var flying: Bool {
    FlightTalk.phase(display.flow.stage) == .flying && !cancelled.withLock { $0 }
  }

  /// The explorer hears of a new or finished area only from the confirmed mission.
  private func redirect() async {
    if display.flow.stage.step == 5 { summarise() }
    guard explored, flying, let mission = talk?.guide.explorationMission, mission != exploring
    else { return }
    // Refused or not, the next look asks again until the explorer has it.
    guard
      (try? await explorer.configure(
        mission: mission, aircraftCeiling: ceiling, legalCeiling: ceiling)) != nil
    else { return }
    exploring = mission
  }

  private func summarise() {
    guard let guide = talk?.guide, let plan else { return }
    let left = guide.plan
    let carry = Set(guide.leftOver.map(\.target.id))
    display.leftOver = guide.leftOver.map { LeftOver(name: $0.target.area.name, kind: $0.kind) }
    display.missing = left.missing.filter { !carry.contains($0) }.compactMap { id in
      (guide.mission.scan.map(\.proposal) + guide.added).first { $0.id == id }?.name
    }
    // The same room, once.
    display.closed = closedOff.filter { area in
      !guide.leftOver.contains { left in
        left.target.area.outline.contains { area.area.depth(of: $0) >= 0 }
      }
    }.map(\.area.name)
    // A later battery's mission already names its own take-off spot.
    let first = guide.mission.launches.isEmpty ? ground?.scan.launch.position : nil
    display.next = FlightPlan(
      after: guide.mission, next: left.next, added: guide.added, site: plan.site,
      leg: display.flow.leg, launch: first, without: carry)
    display.next?.asked = guide.askedThresholds
    display.next?.offered = guide.askedPlaces
  }
}
