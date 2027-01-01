import DroneKit
import Foundation

/// "Clear to land?" on the phone. Nothing about it goes to the web: whoever answers has to see the
/// ground. Holds no place, so it may live across an await.
struct LandingQuestion: Sendable, Equatable {
  let id: Int
  /// The first of this landing, and so the one that is spoken.
  let first: Bool
}

/// Which tap counts. One tap says that the ground under the drone is free now, and is used at once.
/// Nothing is kept for a later landing, another place or the next question.
struct LandingCheck: Sendable {
  /// Long enough to look down and back at the phone. After that somebody may have walked in.
  static let life = 10.0
  /// In less time nobody has looked. Such a tap was meant for what was on the screen before.
  static let glance = 0.5
  /// From the finger to here. A person walks over a metre in this time.
  static let delivery = 1.0
  /// Metres sideways. Beyond that it is other ground than the person looked at.
  static let reach = 0.3
  /// After "Wait".
  static let pause = 5.0
  /// The drone's time to start coming down. Another tap in it would make the guard force a landing.
  static let descent = 3.0

  struct Sight {
    /// The explorer wants to come down, or the guard waits for a person.
    let wanted: Bool
    /// The drone hangs just above the ground and asks by itself. Then that is the place, and a
    /// camera too close to see where it is must not keep it in the air.
    let low: Bool
    /// Nil without a position.
    let place: World?
    /// How often Stop was pressed.
    let stops: Int
  }
  private struct Asked {
    let question: LandingQuestion
    let since, seen: Double
    let place: World?
    let stops: Int

    func stands(_ now: Sight) -> Bool {
      guard now.wanted, now.stops == stops else { return false }
      guard let a = place, let b = now.place else { return now.low }
      return hypot(a.x - b.x, a.z - b.z) <= LandingCheck.reach
    }
  }
  private var current: Asked?
  private var count = 0
  private var spoken = false
  private var quiet = -Double.infinity
  var question: LandingQuestion? { current?.question }

  mutating func look(_ sight: Sight, now: Double) {
    let old = current.flatMap { $0.stands(sight) ? $0 : nil }
    if let old, now - old.since <= Self.life { return }
    current = nil
    if !sight.wanted { spoken = false }
    guard sight.wanted, sight.place != nil || sight.low, now >= quiet else { return }
    count += 1
    // The same words have been on the screen since `seen`, also when this only renews them.
    current = Asked(
      question: LandingQuestion(id: count, first: !spoken), since: now, seen: old?.seen ?? now,
      place: sight.place, stops: sight.stops)
    spoken = true
  }

  mutating func wait(_ question: LandingQuestion, now: Double) {
    guard current?.question == question else { return }
    current = nil
    quiet = now + Self.pause
  }

  /// True once at most for each question.
  mutating func clear(
    _ question: LandingQuestion, pressed: Double, _ sight: Sight, now: Double
  ) -> Bool {
    guard let asked = current, asked.question == question, asked.stands(sight),
      (0...Self.delivery).contains(now - pressed), pressed - asked.seen >= Self.glance,
      (0...Self.life).contains(pressed - asked.since)
    else { return false }
    current = nil
    spoken = false
    quiet = now + Self.descent
    return true
  }
}
