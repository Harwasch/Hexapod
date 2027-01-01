import DroneKit
import Foundation

/// A stationary pass is stepped in world yaw, not integrated stick time.
/// Wait for a second registered picture at each bearing. The normal
/// camera slew, drift control and guard still govern the actual commands.
struct StationTurn {
  private(set) var position: Point?
  private(set) var pitch = 0.0
  private(set) var sector = 0
  private(set) var progress = -Double.infinity
  private var start = 0.0
  private var origin = 0.0
  private var last = -Double.infinity
  private var arrived: Double?
  private var closest = Double.infinity
  private var count = 6

  enum Step { case look(FlightWish), complete, interrupted }

  mutating func next(
    at station: Point, yaw: Double, measured: Double, picture: Double, now: Double,
    lens: Lens, lower: Bool
  ) -> Step {
    guard station.sane, yaw.isFinite, measured.isFinite, picture.isFinite, now.isFinite,
      (0...0.5).contains(now - picture), lens.calibrated, (0.04...10).contains(lens.fx),
      (0...1).contains(lens.cx)
    else { return .interrupted }
    if position != station {
      self = StationTurn()
      position = station
      origin = yaw
      progress = now
      start = now
      // Aim for at least a quarter of a frame of overlap.
      let width = atan(lens.cx / lens.fx) + atan((1 - lens.cx) / lens.fx)
      guard width.isFinite, width > 0 else { return .interrupted }
      count = min(32, max(6, Int(ceil(2 * .pi / (0.75 * width)))))
    }
    guard now - start < 50, now - progress < 6 else { return .interrupted }
    let hold = FlightWish(phase: .turn, gimbalPitch: pitch)
    guard picture > last else { return .look(hold) }
    let interval = min(0.5, picture - last)
    last = picture
    guard abs(measured - pitch) < 0.055 else {
      arrived = nil
      return .look(hold)
    }
    let angle = origin + 2 * Double.pi * Double(sector) / Double(count)
    let delta = wrapped(angle - yaw)
    if abs(delta) + 0.03 < closest {
      closest = abs(delta)
      progress = now
    }
    if abs(delta) > 0.095 {
      arrived = nil
      let cap = min(0.65, VisualGuidance.rate(
        lens: lens, interval: interval, lateral: 0, depth: 1))
      let speed = min(cap, max(0.18, abs(delta) * 3))
      return .look(.init(phase: .turn, turn: delta < 0 ? -speed : speed, gimbalPitch: pitch))
    }
    if arrived == nil || interval > 0.25 {
      arrived = picture
      return .look(hold)
    }
    guard picture - (arrived ?? picture) >= 0.09 else { return .look(hold) }
    progress = now
    closest = .infinity
    arrived = nil
    if sector == count {
      guard pitch == 0, lower else { return .complete }
      pitch = -0.46
      sector = 0
    } else {
      sector += 1
    }
    return .look(.init(phase: .turn, gimbalPitch: pitch))
  }

  /// A lower ring needs spread-out texture in the room, not just one
  /// rich frame. Never look away from a weak lock to finish a ring.
  static func supportsLower(from p: Point, survey: Survey, lens: Lens) -> Bool {
    var supported = 0
    for i in 0..<6 {
      let yaw = Double(i) * .pi / 3
      if survey.landmarks.visible(from: p, yaw: yaw, pitch: -0.46, lens: lens).established {
        supported += 1
      }
    }
    return supported >= 4
  }
}
