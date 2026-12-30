import DroneKit
import Foundation

enum DroneEntry {
  static let key = "drone"
  static func visible(in defaults: UserDefaults = .standard, recording: Bool) -> Bool {
    !recording && defaults.bool(forKey: key)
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
    case .ready, .launch, .turn, .lock, .explore, .lost, .low, .land, .stop, .home: 4
    case .swap, .battery, .copy, .wifi, .done, .retry: 5
    }
  }
  var needsStop: Bool { step == 4 && self != .ready }
}

extension Telemetry {
  var confirmedGround: Bool {
    guard flight == .grounded, motorsOn == false, abs(height ?? .infinity) <= 0.1 else {
      return false
    }
    guard let velocity else { return false }
    return sqrt(dot(velocity, velocity)) <= 0.1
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
  private var tracking = PoseEstimate.State.searching
  private var connected = false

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
      if stage.needsStop { stop() } else if stage.step == 3 || stage == .ready { stage = .missing }
      return
    }
    guard [.searching, .confirm, .joining].contains(stage) else { return }
    switch link {
    case .confirmOnDrone where stage == .searching: stage = .confirm
    case .joining: stage = .joining
    case .ready:
      connected = true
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

  mutating func stop() {
    guard stage.needsStop else { return }
    interrupted = true
    if stage != .land { stage = .stop }
  }

  @discardableResult mutating func receive(_ t: Telemetry, now: Double) -> Bool {
    guard connected || stage.needsStop, now >= lastClock, t.receivedAt >= (started ?? 0),
      Self.fresh(t.receivedAt, at: now), t.receivedAt > (telemetry?.receivedAt ?? -.infinity)
    else { return false }
    lastClock = now
    telemetry = t
    if !stage.needsStop && (stage == .place || stage == .ready)
      && (t.flight == .flying || t.flight == .takingOff || t.flight == .landing
        || t.motorsOn == true)
    {
      stage = .stop
      interrupted = true
    }
    guard stage.needsStop else { return true }
    if t.flight == .flying || t.flight == .landing { airborne = true }
    if t.flight == .landing {
      stage = .land
      interrupted = true
    }
    if t.confirmedGround && t.receivedAt > (started ?? -1)
      && (airborne || t.receivedAt - (started ?? now) >= 8)
    {
      stage = .swap
      connected = false
    } else {
      refresh(now: now)
    }
    return true
  }

  mutating func tracked(_ pose: PoseEstimate, phase: FlightWish.Phase, now: Double) {
    guard stage.needsStop, now >= lastClock, Self.fresh(pose.time, at: now), pose.time > lastPose
    else { return }
    lastClock = now
    lastPose = pose.time
    tracking =
      pose.state == .locked
        && (pose.body?.sound != true || !(0.15...1).contains(pose.confidence)
          || !(0...0.3).contains(pose.error))
      ? .lost : pose.state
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
    if tracking != .locked {
      stage = .lock
    } else {
      switch lastPhase {
      case .turn: stage = .turn
      case .explore: stage = .explore
      case .goHome: stage = .home
      case .land, .done, .hover: stage = .lock
      }
    }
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
