import DroneKit
import Foundation

enum DroneEntry {
  static let key = "drone"
  static func visible(in defaults: UserDefaults = .standard, recording: Bool) -> Bool {
    !recording && defaults.bool(forKey: key)
  }
  /// Over the slide. Until its bench tests are passed a real drone never flies by itself, and the
  /// guard refuses the take-off whatever is on the screen.
  static func readyTitle(_ profile: DroneProfile, canLaunch: Bool) -> String {
    if !FlightGuardCore.eligible(profile) { return "Flight locked" }
    return canLaunch ? DroneStage.ready.rawValue : "Locking on"
  }
  /// What a real drone still has to be measured for, under "Flight locked". The guard's own list
  /// decides, so a test it adds shows up here by its name.
  static func missing(
    _ profile: DroneProfile, of required: Set<String> = FlightGuardCore.requiredProof
  ) -> [String] {
    guard !profile.simulated else { return [] }
    var keys = required.subtracting(profile.proven)
    if !profile.lens.calibrated { keys.insert("lens") }
    if profile.fullStick?.braking == nil || profile.fullStick?.takeOffExcursion == nil {
      keys.insert("sticks")
    }
    return keys.sorted().map { key in
      key == "gps"
        ? "GPS" : key.prefix(1).uppercased() + key.dropFirst().replacingOccurrences(of: "-", with: " ")
    }
  }
  static func launch(_ arguments: [String] = ProcessInfo.processInfo.arguments) -> Bool {
    #if DEBUG
      arguments.contains("--drone")
    #else
      false
    #endif
  }
}

enum DroneStage: String, CaseIterable, Sendable {
  case spin = "Spin"
  case scanning = "Keep turning"
  case space = "Space"
  case searching = "Searching"
  case confirm = "Hold button"
  case joining = "Joining"
  case missing = "Not found"
  case place = "Tap to place"
  case ready = "Ready"
  case launch = "Starting"
  case turn = "Turning"
  case lock = "Locking on"
  case explore = "Exploring"
  case lost = "Lock lost"
  case low = "Low battery"
  case land = "Landing"
  case stop = "Stopping"
  /// Hovering over something. Only a person may say that the ground is clear.
  case obstructed = "Not clear below"
  /// Hovering without a landing, because the guard has nowhere to go. It may still sort itself out.
  case held = "Holding"
  /// The link dropped in flight. It comes back for landing only.
  case reconnecting = "Reconnecting"
  /// An earlier run of the app never saw this drone land.
  case unresolved = "Finding drone"
  /// It hovers where a person stopped the scan for a moment.
  case paused = "Paused"
  case home = "Returning"
  case swap = "Landed"
  case battery = "Swap battery"
  case copy = "Copying files"
  case wifi = "Waiting for Wi-Fi"
  case done = "Saved"
  case retry = "Check files"

  var step: Int {
    switch self {
    case .spin, .scanning: 1
    case .space: 2
    case .searching, .confirm, .joining, .missing, .place: 3
    case .ready, .launch, .turn, .lock, .explore, .lost, .low, .land, .stop, .home, .paused,
      .obstructed, .held, .reconnecting, .unresolved:
      4
    case .swap, .battery, .copy, .wifi, .done, .retry: 5
    }
  }
  var needsStop: Bool { step == 4 && self != .ready }
  /// The guard waits for a person, who is then asked "Clear to land?".
  var waitsForPerson: Bool { self == .obstructed || self == .held }
}

/// What the guard needs help with, in the words over the flight.
enum FlightHelp: String, Sendable {
  case below = "Not clear below"
  /// Nothing was seen there. The camera can't look straight down, so a person does.
  case look = "Ready to land"
  case spot = "No clear spot"
  case edge = "Way back blocked"
  case wayBack = "Finding the way back"

  init(_ reason: FlightGuardCore.HelpReason) {
    switch reason {
    case .noSafeDiversion: self = .spot
    case .reentryBlocked: self = .edge
    case .noWayHome: self = .wayBack
    case .landingSiteUnverified, .confirmationRequested: self = .look
    default: self = .below
    }
  }
}

extension Telemetry {
  var confirmedGround: Bool {
    guard flight == .grounded, motorsOn == false, abs(height ?? .infinity) <= 0.1 else {
      return false
    }
    guard let velocity else { return false }
    return sqrt(dot(velocity, velocity)) <= 0.1
  }

  /// The aircraft can ask to land without a newer motion report, so equal times still count when
  /// anything about safety changed.
  func adds(to old: Telemetry?) -> Bool {
    guard let old else { return true }
    if let mine = sourceOrder, let theirs = old.sourceOrder, mine != theirs { return mine > theirs }
    if receivedAt != old.receivedAt { return receivedAt > old.receivedAt }
    return batteryCritical != old.batteryCritical || landingDemanded != old.landingDemanded
      || confirmationRequestedAt != old.confirmationRequestedAt
      || batteryPercent != old.batteryPercent
  }
}

struct DroneFlow: Sendable {
  private(set) var stage: DroneStage = .spin
  private(set) var telemetry: Telemetry?
  private(set) var leg = 0
  private(set) var resume: Data?
  private var started: Double?
  private var airborne = false
  private var interrupted = false
  private var lastClock = -Double.infinity
  private var lastPose = -Double.infinity
  private var lastPhase = FlightWish.Phase.hover
  /// The guard's own landing, when it was last reported. Nil for one a person asked for.
  private var landingSince: Double?
  /// The guard's landing may still end in flight, so nobody should take it for the end of the flight.
  var mayFlyOn: Bool { landingSince != nil && stage == .land }
  /// When it last flew somewhere or turned.
  private var moved: Double?
  private var tracking = PoseEstimate.State.searching
  private var connected = false
  /// This run of the app has heard from the drone.
  private var met = false
  private(set) var paused = false
  private var helpSince: Double?
  private var stuck = false
  /// Why the guard is waiting for a person, while the screen says so.
  private(set) var help: FlightHelp?
  /// The words at the top while flying.
  var title: String { stage.waitsForPerson ? (help?.rawValue ?? stage.rawValue) : stage.rawValue }
  /// Landing a drone left over from an earlier run. There is no scan to save afterwards.
  private(set) var recovered = false

  /// Opens straight into landing the drone that was last seen flying.
  static func unresolved(leg: Int) -> Self {
    var flow = Self()
    flow.stage = .unresolved
    flow.leg = leg
    flow.interrupted = true
    flow.recovered = true
    return flow
  }

  mutating func start() { if stage == .spin { stage = .scanning } }
  mutating func mapped() { if stage == .scanning { stage = .space } }
  mutating func pair() {
    guard [.space, .battery, .missing].contains(stage) else { return }
    stage = .searching
    connected = false
    telemetry = nil
  }
  mutating func link(_ link: DroneEvent.Link) {
    if case .lost = link {
      connected = false
      if stage.needsStop {
        interrupted = true
        settle()
      } else if stage.step == 3 || stage == .ready {
        stage = .missing
      }
      return
    }
    if stage.needsStop {
      if link == .ready { rejoined() }
      return
    }
    guard [.searching, .confirm, .joining].contains(stage) else { return }
    switch link {
    case .confirmOnDrone where stage == .searching: stage = .confirm
    case .joining: stage = .joining
    case .ready:
      connected = true
      met = true
      stage = .place
    default: break
    }
  }
  mutating func placed() { if stage == .place && connected { stage = .ready } }

  static func fresh(_ time: Double, at now: Double) -> Bool {
    now.isFinite && time >= 0 && time <= now && now - time <= 0.5
  }

  mutating func slide(_ fraction: Double, now: Double) -> Bool {
    guard stage == .ready, connected, now >= lastClock, (0.94...1).contains(fraction),
      let t = telemetry, Self.fresh(t.receivedAt, at: now), t.confirmedGround,
      !t.batteryCritical, t.landingReason == nil, let b = t.batteryPercent, (0...100).contains(b)
    else { return false }
    lastClock = now
    started = now
    stage = .launch
    return true
  }

  /// The guard turned the slide down before anything was sent, so the person may try again.
  mutating func refused() {
    guard stage == .launch, !interrupted else { return }
    started = nil
    stage = .ready
  }

  mutating func stop() {
    guard stage.needsStop else { return }
    interrupted = true
    landingSince = nil
    if [.lost, .low, .held].contains(stage) { stage = .stop }
    settle()
  }

  /// Flying, by a known position, with nobody and nothing already bringing it down.
  var mayPause: Bool { !interrupted && [.turn, .lock, .explore, .home].contains(stage) }
  /// It moves as the explorer wishes.
  var goesOn: Bool { mayPause }
  var mayComeHome: Bool {
    !interrupted && [.turn, .lock, .explore, .paused].contains(stage)
  }
  mutating func pause() {
    guard mayPause else { return }
    paused = true
    stage = .paused
  }
  mutating func carryOn() {
    guard paused else { return }
    paused = false
    if !interrupted { refresh(now: lastClock) }
  }

  private mutating func rejoined() {
    connected = true
    met = true
    if interrupted { settle() }
  }

  /// Once a landing is due only these stages remain, whatever the explorer or the tracker say.
  private mutating func settle() {
    if !connected {
      stage = met ? .reconnecting : .unresolved
    } else if stuck {
      stage = .obstructed
    } else if telemetry?.flight == .landing || telemetry?.landingDemanded == true {
      stage = .land
    } else if ![.low, .lost, .stop, .land].contains(stage) {
      stage = landingSince == nil ? .stop : .land
    }
  }

  /// The guard's view of the flight. It asks for help in many cases that solve themselves; the
  /// person is asked only when the drone has stopped where it is, landing or not.
  mutating func heed(landing: Bool, help reason: FlightHelp?, now: Double) {
    guard stage.needsStop else { return }
    let hovering =
      telemetry.map {
        Self.fresh($0.receivedAt, at: now) && ($0.flight == .flying || $0.flight == .landing)
          && ($0.confirmationRequestedAt != nil || ($0.velocity?.y ?? 0) > -0.03)
      } == true
    helpSince = reason != nil && connected && hovering ? helpSince ?? now : nil
    stuck = helpSince.map { now - $0 >= 0.5 } ?? false
    help = stuck ? reason : nil
    if landing, interrupted, landingSince != nil { landingSince = now }
    // Its own landing for a lost picture ends when the picture is back in time: it flies on.
    if !landing, let since = landingSince, now - since >= 1, telemetry?.flight == .flying,
      telemetry?.landingDemanded != true
    {
      interrupted = false
      landingSince = nil
      refresh(now: now)
      return
    }
    if landing && !interrupted {
      interrupted = true
      landingSince = now
      if ![.low, .lost].contains(stage) { stage = .land }
    }
    if interrupted { settle() } else if stuck || stage == .held { refresh(now: now) }
  }

  /// Only the guard ends a flight: one report of ground can be false.
  mutating func landed(now: Double) -> Bool {
    guard stage.needsStop, let t = telemetry, t.confirmedGround, Self.fresh(t.receivedAt, at: now)
    else { return false }
    return grounded()
  }

  /// A person looking at the drone says it is down.
  @discardableResult mutating func grounded() -> Bool {
    guard stage.needsStop else { return false }
    stage = .swap
    connected = false
    return true
  }

  @discardableResult mutating func receive(_ t: Telemetry, now: Double) -> Bool {
    guard connected || stage.needsStop, now >= lastClock, t.receivedAt >= (started ?? 0),
      Self.fresh(t.receivedAt, at: now), t.adds(to: telemetry)
    else { return false }
    lastClock = now
    telemetry = t
    if !stage.needsStop && (stage == .place || stage == .ready)
      && (t.flight == .flying || t.flight == .takingOff || t.flight == .landing
        || t.motorsOn == true || t.landingDemanded)
    {
      stage = .stop
      interrupted = true
    }
    guard stage.needsStop else { return true }
    if t.flight == .flying || t.flight == .landing { airborne = true }
    if t.flight == .landing || t.landingDemanded { interrupted = true }
    if !connected { rejoined() }
    if interrupted { settle() } else { refresh(now: now) }
    return true
  }

  mutating func tracked(_ pose: PoseEstimate, phase: FlightWish.Phase, now: Double) {
    guard stage.needsStop, now >= lastClock, Self.fresh(pose.time, at: now), pose.time > lastPose
    else { return }
    lastClock = now
    lastPose = pose.time
    tracking =
      pose.state == .locked && !(pose.usableLock && pose.body?.sound == true) ? .lost : pose.state
    lastPhase = phase
    refresh(now: now)
  }

  mutating func refresh(now: Double) {
    guard stage.needsStop, !interrupted, let t = telemetry else { return }
    guard now >= lastClock && Self.fresh(t.receivedAt, at: now) else {
      stage = .lost
      return
    }
    lastClock = now
    if stuck {
      stage = .held
      return
    }
    if t.batteryCritical || (t.batteryPercent ?? 100) <= 20 {
      stage = .low
      return
    }
    guard t.flight == .flying, t.motorsOn == true else {
      stage = airborne ? .lost : .launch
      return
    }
    guard Self.fresh(lastPose, at: now), tracking != .lost else {
      stage = .lost
      return
    }
    // A lost position, a low battery or a landing says more than the pause.
    if paused {
      stage = .paused
      return
    }
    if tracking != .locked {
      stage = .lock
    } else {
      switch lastPhase {
      case .turn: move(.turn, at: now)
      case .explore: move(.explore, at: now)
      case .goHome: move(.home, at: now)
      // It stops for every picture and every look ahead. That is part of exploring, not news.
      case .land, .done, .hover:
        guard let moved, now - moved < 3, [.turn, .explore, .home].contains(stage) else {
          stage = .lock
          return
        }
      }
    }
  }

  private mutating func move(_ next: DroneStage, at now: Double) {
    stage = next
    moved = now
  }

  mutating func swap(_ saved: Data) {
    guard stage == .swap, !saved.isEmpty, leg < 255 else { return }
    let next = leg + 1
    let clock = lastClock
    self = Self()
    stage = .battery
    leg = next
    resume = saved
    lastClock = clock
  }
  mutating func copy() { if stage == .swap || stage == .retry { stage = .copy } }
  mutating func copied() { if stage == .copy { stage = .wifi } }
  mutating func failed() { if stage == .copy || stage == .wifi { stage = .retry } }
  mutating func saved() { if stage == .wifi { stage = .done } }
}
