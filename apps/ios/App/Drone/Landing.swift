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
  /// From the finger to the guard, with the time a tap is held. A person walks over a metre in it.
  static let delivery = 1.0
  /// How long the position or the wish to land may be missing under a question. They drop out for a
  /// fraction of a second all the time, and a finger on its way must not hit another question.
  static let gap = 1.0
  /// Metres sideways. Beyond that it is other ground than the person looked at.
  static let reach = 0.3
  /// After "Wait".
  static let pause = 5.0
  /// The drone's time to start coming down. Another tap in it would make the guard force a landing.
  static let descent = 3.0

  struct Sight {
    /// The explorer wants to come down.
    var finished = false
    /// The guard waits for a person.
    var waits = false
    /// The guard is coming down by itself.
    var landing = false
    /// Touched down, or nobody is at the screen.
    var ended = false
    /// The drone hangs just above the ground and asks by itself. Then that is the place, and a
    /// camera too close to see where it is must not keep it in the air.
    var low = false
    /// Nil without a position.
    var place: World?
    /// When the picture of that place was taken.
    var placedAt = Double.infinity
    /// How often Stop was pressed.
    var stops = 0
    var wanted: Bool { !ended && (waits || (finished && !landing)) }
  }
  enum Tap { case refused, held, counts }
  private enum Fit { case fits, missing, over }

  private struct Asked {
    let question: LandingQuestion
    let since, seen: Double
    let place: World?
    let stops: Int
    /// The guard waited for a person while this was open.
    var waits: Bool
    /// When everything was last there.
    var good: Double

    func fit(_ now: Sight) -> Fit {
      // A landing that the guard begins under the explorer's question waits for nobody.
      if now.ended || now.stops != stops || (now.landing && !now.waits && !waits) { return .over }
      if let a = place, let b = now.place {
        if hypot(a.x - b.x, a.z - b.z) > LandingCheck.reach { return .over }
        return now.wanted ? .fits : .missing
      }
      return now.wanted && now.low ? .fits : .missing
    }
  }
  private var current: Asked?
  /// When the finger came down, for the one tap that waits for the position to return.
  private var held: Double?
  private var count = 0
  private var spoken = false
  private var quiet = -Double.infinity
  var question: LandingQuestion? { current?.question }

  /// True when a held tap counts now.
  mutating func look(_ sight: Sight, now: Double) -> Bool {
    if let pressed = held, now - pressed > Self.delivery { held = nil }
    var renewed: Double?
    if var asked = current {
      switch asked.fit(sight) {
      case .fits:
        // Low is no proof that this is still the place the person looked at.
        if held != nil && sight.place != nil && asked.place != nil {
          take(now)
          return true
        }
        asked.good = max(asked.good, sight.place == nil ? now : min(now, sight.placedAt))
        asked.waits = asked.waits || sight.waits
        current = asked
        if held != nil || now - asked.since <= Self.life { return false }
        // The same words stay on the screen.
        renewed = asked.seen
      case .missing:
        if now - asked.good <= Self.gap { return false }
      case .over: break
      }
      current = nil
      held = nil
    }
    if !sight.wanted { spoken = false }
    guard sight.wanted, sight.place != nil || sight.low, now >= quiet else { return false }
    count += 1
    current = Asked(
      question: LandingQuestion(id: count, first: !spoken), since: now, seen: renewed ?? now,
      place: sight.place, stops: sight.stops, waits: sight.waits,
      good: sight.place == nil ? now : min(now, sight.placedAt))
    spoken = true
    return false
  }

  mutating func wait(_ question: LandingQuestion, now: Double) {
    guard current?.question == question else { return }
    current = nil
    held = nil
    quiet = now + Self.pause
  }

  /// Counts once at most for each question.
  mutating func clear(
    _ question: LandingQuestion, pressed: Double, _ sight: Sight, now: Double
  ) -> Tap {
    guard held == nil, let asked = current, asked.question == question,
      (0...Self.delivery).contains(now - pressed), pressed - asked.seen >= Self.glance,
      (0...Self.life).contains(pressed - asked.since)
    else { return .refused }
    switch asked.fit(sight) {
    case .over: return .refused
    case .missing:
      guard now - asked.good <= Self.gap else { return .refused }
      held = pressed
      return .held
    case .fits:
      take(now)
      return .counts
    }
  }

  private mutating func take(_ now: Double) {
    current = nil
    held = nil
    spoken = false
    quiet = now + Self.descent
  }
}
