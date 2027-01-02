import Foundation

/// One episode across a run of bad fixes. A different symptom does not
/// buy another six seconds. Never give a missing corridor a land timer.
struct RoomInterruptions {
  enum Cause: String {
    case reserve, order, aircraft, latched, changed
    case fix, confidence, limits, camera, landmarks
    case pad, route, current, unavailable

    var group: String {
      switch self {
      case .reserve, .order, .aircraft, .latched, .changed: return "A"
      case .fix, .confidence, .limits, .camera, .landmarks: return "B"
      case .pad, .route, .current, .unavailable: return "C"
      }
    }
  }
  enum Action { case hold, retrace, returning, look, resume }
  private(set) var active: Cause?
  private var since = 0.0
  private var groupSince = 0.0
  private var retracing = false

  @discardableResult
  mutating func record(_ cause: Cause?, at now: Double) -> Action {
    if cause != active {
      if let active {
        let outcome = cause == nil ? "cured" : "changed"
        print("ROOM_EVENT", now, active.rawValue, outcome, now - since)
      }
      if active?.group != cause?.group {
        groupSince = now
        retracing = false
      }
      active = cause
      since = now
      if let cause { print("ROOM_EVENT", now, cause.rawValue, "start", 0) }
    }
    guard let cause else { return .resume }
    if cause.group == "A" { return .returning }
    if cause.group == "C" { return .look }
    if now - groupSince < 6 { return .hold }
    if !retracing {
      retracing = true
      print("ROOM_RETRACE", now, cause.rawValue)
    }
    return now - groupSince < 9 ? .retrace : .returning
  }
}

/// Judge the current exposure using the room shutter and a near subject.
/// Hold long enough to span a scoring period, even if pictures repeat.
struct RoomShutter {
  private var previous: (time: Double, yaw: Double, pitch: Double)?
  private var quiet: Double?
  mutating func ready(time: Double, yaw: Double, pitch: Double, speed: Double) -> Bool {
    guard let old = previous else {
      previous = (time, yaw, pitch)
      return false
    }
    let dt = time - old.time
    guard dt > 0 else { return false }
    previous = (time, yaw, pitch)
    let rate = (abs(wrapped(yaw - old.yaw)) + abs(pitch - old.pitch)) / dt
    guard dt <= 0.35,
      PicturePrice(focal: 2112, exposure: 1.0 / 120).smear(
        depth: 0.5, lateral: speed, angular: rate) <= 1
    else {
      quiet = nil
      return false
    }
    quiet = quiet ?? time
    return time - (quiet ?? time) >= 0.25
  }
}

struct RoomClock {
  private var empty = Double.infinity
  mutating func update(at now: Double, endurance: Double, percent: Double?) -> Double {
    if let percent, (0...100).contains(percent) {
      empty = min(empty, now + endurance * percent / 100)
    }
    return empty - now - max(15, endurance * 0.2)
  }
}

struct RoomAttempts {
  private var places = [Key: [Point]]()
  func available(_ key: Key, from p: Point) -> Bool {
    (places[key] ?? []).filter { ($0 - p).length < 0.32 }.count < 3
  }

  /// Charge before a proof look. Jitter must not reset a site's allowance.
  mutating func claim(_ key: Key, from p: Point) -> Bool {
    guard available(key, from: p) else { return false }
    places[key, default: []].append(p)
    return true
  }
}
