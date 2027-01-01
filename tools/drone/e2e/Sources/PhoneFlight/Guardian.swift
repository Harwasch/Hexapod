import DroneKit
import DroneSimulated
import Foundation

@testable import DroneExplore
@testable import DroneSupport

/// What the guard holds at one moment, only read. The guard itself has no window for this.
final class GuardView: @unchecked Sendable {
  let core: FlightGuardCore
  let wish: FlightWish
  let pose: PoseEstimate
  let telemetry: Telemetry
  let space: any FreeSpace
  let budget: ReturnBudget
  let appAt: Double
  /// The next tick decides anew from exactly these values.
  let fresh: Bool
  let decision: FlightGuardCore.Decision?

  init(_ guardian: FlightGuard) {
    let m = Mirror(reflecting: guardian)
    func read<T>(_ name: String, _ type: T.Type = T.self) -> T {
      guard let value = m.descendant(name) as? T else { quit("The guard has no \(name)") }
      return value
    }
    core = read("core")
    wish = read("wish")
    pose = read("pose")
    telemetry = read("telemetry")
    budget = read("returnBudget")
    appAt = read("appAt")
    guard let space = m.descendant("space") as? any FreeSpace else { quit("The guard has no space") }
    self.space = space
    let waits = m.descendant("pending", "some") as? FlightGuardCore.Decision
    fresh = read("running") && waits == nil
    decision = m.descendant("decision", "some") as? FlightGuardCore.Decision
  }

  func inputs(
    _ now: Double, _ command: FlightGuardCore.OperatorCommand, _ profile: DroneProfile
  ) -> GuardInputs {
    GuardInputs(
      prior: core, map: space, now: now, appAt: appAt, pose: pose, telemetry: telemetry,
      command: command, budget: budget, profile: profile)
  }
}

/// The app's guard, unchanged. Notes what goes in and what comes out.
final class WatchedGuard: MissionGuard, @unchecked Sendable {
  let inner: FlightGuard
  private let log: FlightLog
  init(_ inner: FlightGuard, _ log: FlightLog) { (self.inner, self.log) = (inner, log) }

  func previewMission(_ draft: Mission) async -> ShownMission? { await inner.previewMission(draft) }
  func confirmByPersonPress(
    _ shown: ShownMission, current: Mission, using controls: MissionControls
  ) async -> Mission? {
    await inner.confirmByPersonPress(shown, current: current, using: controls)
  }
  func withdrawArea(_ id: String) async { await inner.withdrawArea(id) }
  func claimUnresolvedFlight() async throws -> UnresolvedFlight? {
    try await inner.claimUnresolvedFlight()
  }
  func confirmGroundByPersonPress(_ receipt: UnresolvedFlight) async throws {
    try await inner.confirmGroundByPersonPress(receipt)
  }
  func observe(_ sample: Telemetry) async { await inner.observe(sample) }
  func steer(_ order: FlightOrder, pose: PoseEstimate, at: Double, mark: UInt64) async {
    log.camera.order()
    await inner.steer(order, pose: pose, at: at, mark: mark)
  }
  func verdict(_ pause: FlightPause) async -> FlightGuardCore.Reason? { await inner.verdict(pause) }
  func status() async -> GuardStatus { await inner.status() }
  func setRecording(_ on: Bool) async throws { try await inner.setRecording(on) }

  func launch() async throws {
    let before = GuardView(inner)
    defer { log.pressed(.takeOff, before, inner) }
    try await inner.launch()
  }
  func stop() async {
    let before = GuardView(inner)
    await inner.stop()
    log.pressed(.stop, before, inner)
  }
  func land() async {
    let before = GuardView(inner)
    await inner.land()
    log.pressed(.land, before, inner)
  }
  func landHere() async {
    let before = GuardView(inner)
    log.person?.counted()
    await inner.landHere()
    log.pressed(.landHere, before, inner)
  }
}

/// One line for every 50 ms in the harness's own form, so its reports read both loops. A line holds
/// what the guard decided at its tick, or at a press until the next one.
final class FlightLog: @unchecked Sendable {
  fileprivate final class Line: @unchecked Sendable {
    let i: Int
    let time: Double
    let moment: Moment
    let before: GuardView
    let shot: Shot?
    /// Counts the pictures the app took up; it skips some of the camera's.
    let picture: Int?
    let coverage: (coarse: Double, close: Double, surface: Double)
    var after: GuardView
    var press: (command: FlightGuardCore.OperatorCommand, time: Double, before: GuardView)?
    init(
      _ i: Int, _ time: Double, _ moment: Moment, _ before: GuardView, _ after: GuardView,
      _ shot: Shot?, _ picture: Int?, _ coverage: (Double, Double, Double)
    ) {
      (self.i, self.time, self.moment) = (i, time, moment)
      (self.before, self.after, self.coverage) = (before, after, coverage)
      (self.shot, self.picture) = (shot, picture)
    }
  }
  let camera: PhoneCamera
  var person: PhonePerson?
  private let time: VirtualTime
  private let aircraft: PhoneAircraft
  private let explorer: DroneExplorer
  private let direction: DirectionLog
  private let audit = Audit()
  private var plan: Footprint
  private var surface: Surface?
  private var line: Line?
  private var shown = -1
  private var count = 0
  private var pictures = 0
  private(set) var last = ""
  private(set) var end = 0.0

  init(
    _ site: Site, _ directory: String, _ camera: PhoneCamera, _ aircraft: PhoneAircraft,
    _ explorer: DroneExplorer, _ time: VirtualTime
  ) throws {
    guard let direction = try DirectionLog(directory, site: site) else {
      throw DroneFailure.refused("No log")
    }
    (self.direction, self.camera, self.aircraft) = (direction, camera, aircraft)
    (self.explorer, self.time) = (explorer, time)
    plan = Footprint(site.world)
    surface = site.world.home < 8 ? Surface(site.world) : nil
  }

  var coverage: (coarse: Double, close: Double, surface: Double) {
    (plan.coarse, plan.close, surface?.coverage ?? 0)
  }

  /// The guard's own 20 Hz. Its watchdog starts with the take-off, and before that there is only
  /// what it thinks of each picture.
  func tick(_ guardian: FlightGuard, _ n: Int) async throws {
    try await finish()
    observe(n)
    let before = GuardView(guardian)
    let moment = aircraft.moment
    await guardian.tick()
    note(before, GuardView(guardian), moment)
  }

  private func observe(_ n: Int) {
    guard aircraft.moment.state.flight == .flying, n % 5 == 0 else { return }
    plan.observe(aircraft.moment.state.truth)
    surface?.observe(aircraft.moment.state.truth)
  }

  private func note(_ before: GuardView, _ after: GuardView, _ moment: Moment) {
    guard after.decision != nil else { return }
    let shot = camera.ordered.flatMap { $0.id > shown ? $0 : nil }
    shown = shot?.id ?? shown
    line = Line(count, time.now, moment, before, after, shot, shot.map { _ in pictures }, coverage)
    if shot != nil { pictures += 1 }
    end = time.now
    count += 1
  }

  /// A landing already sent keeps its line.
  func pressed(
    _ command: FlightGuardCore.OperatorCommand, _ before: GuardView, _ guardian: FlightGuard
  ) {
    let after = GuardView(guardian)
    guard let line, let decision = after.decision,
      decision.action != .none || line.after.decision?.action == FlightGuardCore.Action.none
    else { return }
    line.press = (command, time.now, before)
    line.after = after
  }

  func finish() async throws {
    guard let line else { return }
    self.line = nil
    try await explorer.write(Entry(self, line))
  }

  final class Entry: @unchecked Sendable {
    private let log: FlightLog
    private let line: Line
    fileprivate init(_ log: FlightLog, _ line: Line) { (self.log, self.line) = (log, line) }
    func write(_ explorer: isolated DroneExplorer) throws { try log.write(line, explorer) }
  }

  private func write(_ line: Line, _ explorer: isolated DroneExplorer) throws {
    guard let decision = line.after.decision else { return }
    let profile = aircraft.profile
    let view = line.press?.before ?? line.before
    let command = line.press?.command ?? .none
    let input = view.inputs(line.press?.time ?? line.time, command, profile)
    // Only a decision made from these very values can be made again to see what refused it.
    let refusal =
      line.press != nil || line.before.fresh
      ? try audit.inspect(
        input, wish: view.wish, decision: decision, delivered: true, alternatives: false) : nil
    let descent = LandingAudit(
      input, after: line.after.core, decision: decision, shaftAge: refusal?.shaftAge, applied: true)
    last = String(describing: decision.reason)
    try direction.append(
      line.before.inputs(line.time, command, profile), i: line.i, n: line.picture,
      state: line.moment.state, wish: line.before.wish, decision: decision, refusal: refusal,
      explorer: explorer, descent: descent, paired: line.shot?.telemetry,
      exposure: line.shot?.exposure, estimate: line.shot?.estimate,
      pictureFlight: line.shot?.flight, coarse: line.coverage.coarse, close: line.coverage.close,
      surface: line.coverage.surface)
  }
}

extension DroneExplorer {
  fileprivate func write(_ entry: FlightLog.Entry) throws { try entry.write(self) }
}
