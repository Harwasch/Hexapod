import DroneKit
import DroneSimulated
import Foundation

@testable import DroneSupport

/// The newest picture of the app's screen.
final class PhoneScreen: @unchecked Sendable {
  private var last: MissionSnapshot?
  private var stages = [DroneStage]()
  private let time: VirtualTime

  init(_ mission: DroneMission, _ time: VirtualTime) {
    self.time = time
    Task { [self] in for await value in mission.displays { show(value) } }
  }
  private func show(_ value: MissionSnapshot) {
    last = value
    guard value.display.flow.stage != stages.last else { return }
    stages.append(value.display.flow.stage)
    let line = String(format: "%8.2f  %@\n", time.now, value.display.title)
    FileHandle.standardError.write(Data(line.utf8))
  }
  var clear: LandingQuestion? { last?.display.clear }
  var stage: DroneStage { last?.display.flow.stage ?? .spin }
  /// The outline over the slide, while the slide would count.
  var area: ShownMission? { last?.display.canLaunch == true ? last?.display.area : nil }
}

/// Slides once the app is ready, and answers "Clear to land?" the given time after it came up. A yes
/// only when the ground really is free. Acts through the screen alone. `SORTIE_LAND_PERSON` is the
/// harness's: yes:SECONDS, no or none.
final class PhonePerson: @unchecked Sendable {
  private struct Asked {
    /// The app's number of the question, and the log's, which counts every one.
    let id: LandingQuestion
    let serial: Int
    let born: Double
    var due: Double
    var pressed: Double?
  }
  private let policy: String
  private let delay: Double
  private let mission: DroneMission
  private let screen: PhoneScreen
  private let aircraft: PhoneAircraft
  private let time: VirtualTime
  private var asked: Asked?
  private var serial = 0
  /// When the next slide may begin.
  private var ready: Double?
  private var sliding = false
  private var airborne = false
  /// The line of the log that a press belongs to.
  private var tick = 0.0
  private(set) var events = [LandingPerson.Event]()

  init(
    _ policy: String, _ mission: DroneMission, _ screen: PhoneScreen, _ aircraft: PhoneAircraft,
    _ time: VirtualTime
  ) throws {
    (self.policy, self.mission, self.screen) = (policy, mission, screen)
    (self.aircraft, self.time) = (aircraft, time)
    switch policy {
    case "none": delay = .infinity
    case "no": delay = 0.5
    default:
      guard policy.hasPrefix("yes:"), let seconds = Double(policy.dropFirst(4)),
        seconds.isFinite, seconds >= 0
      else { throw DroneFailure.refused("Invalid landing answer") }
      delay = max(0.5, seconds)
    }
  }

  private var free: Bool {
    let truth = aircraft.moment.state.truth
    return LandingPerson.clear(truth.world, at: truth.body.position)
  }

  private func log(
    _ kind: String, clear: Bool? = nil, id: Int? = nil, reason: String? = nil,
    pressed: Double? = nil
  ) {
    events.append(
      LandingPerson.Event(
        kind: kind, time: tick, place: aircraft.moment.state.truth.body.position, clear: clear,
        id: id, reason: reason, pressed: pressed))
  }

  func look() {
    tick = time.now
    slide()
    let flight = aircraft.moment.state.flight
    airborne = airborne || flight != .grounded
    if airborne && flight == .grounded {
      if events.last?.kind != "touchdown" {
        withdraw("touchdown")
        log("touchdown")
      }
      return
    }
    see(screen.clear)
    answer()
  }

  private func slide() {
    guard !sliding, aircraft.launch == nil, let area = screen.area else { return }
    // Looks for two seconds from the first chance on, then tries whenever it can, once a second.
    let since = ready ?? tick + 2
    ready = since
    guard tick >= since else { return }
    sliding = true
    ready = tick + 1
    Task { [self] in
      let went = await mission.slide(1, shown: area)
      FileHandle.standardError.write(Data((went ? "slide\n" : "slide refused\n").utf8))
      sliding = false
    }
  }

  private func withdraw(_ reason: String) {
    guard let q = asked else { return }
    log("withdraw", id: q.serial, reason: reason, pressed: q.pressed)
    asked = nil
  }

  private func see(_ question: LandingQuestion?) {
    guard let question else { return withdraw(screen.stage.rawValue) }
    if let q = asked {
      if q.id.id == question.id { return }
      // The same words under a new number are the same question to a person.
      if tick > q.born + LandingCheck.life {
        serial += 1
        asked = Asked(
          id: question, serial: serial, born: tick, due: max(q.due, tick + LandingCheck.glance))
        log("renew", id: serial)
        return
      }
      withdraw("replaced")
    }
    serial += 1
    asked = Asked(id: question, serial: serial, born: tick, due: tick + delay)
    log("ask", id: serial)
  }

  private func answer() {
    guard var q = asked else { return }
    if let pressed = q.pressed {
      guard tick > pressed + LandingCheck.delivery else { return }
      log("expired", id: q.serial, pressed: pressed)
      q.pressed = nil
      q.due = tick + delay
      asked = q
      return
    }
    guard tick >= q.due, tick >= q.born + LandingCheck.glance, tick <= q.born + LandingCheck.life
    else { return }
    guard policy != "no", free else {
      log("no", clear: free, id: q.serial, pressed: tick)
      asked = nil
      Task { [mission, id = q.id] in await mission.waitToLand(id) }
      return
    }
    q.pressed = tick
    asked = q
    Task { [mission, tick, id = q.id] in await mission.clearToLand(id, pressed: tick) }
  }

  /// The tap has got as far as the guard.
  func counted() {
    guard let q = asked else { return }
    log("yes", clear: free, id: q.serial, pressed: q.pressed)
    asked = nil
  }
}
