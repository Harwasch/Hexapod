import Foundation

/// A flight by itself only in a room without people. Off until the owner has decided. All of it hangs
/// on this one constant, and none of it reaches the guard: a word is no proof, and lifts no limit.
enum EmptyRoom {
  static let asks = false
}

/// "Nobody in here", said by the person with the phone right before one take-off.
struct EmptyRoomCheck: Sendable {
  /// After that somebody may have walked in.
  static let life = 60.0
  /// In less time nobody has looked around.
  static let glance = 0.5
  /// From the finger to here.
  static let delivery = 1.0

  private var said: Double?
  /// When a person was last seen. There is no opposite: not seeing anybody means nothing, so it can't
  /// be told to this check, and time alone takes no sighting back.
  private var seen: Double?
  var interrupted: Bool { seen != nil }

  /// In flight a tap only answers a sighting. Nothing of it is left for the next take-off.
  mutating func say(pressed: Double, now: Double, flying: Bool) -> Bool {
    guard now.isFinite, pressed <= now, now - pressed <= Self.delivery,
      seen.map({ pressed - $0 >= Self.glance }) ?? !flying
    else { return false }
    seen = nil
    said = flying ? nil : pressed
    return true
  }
  func holds(now: Double) -> Bool {
    guard let said, seen == nil else { return false }
    return now >= said && now - said <= Self.life
  }
  mutating func saw(now: Double) {
    said = nil
    seen = max(seen ?? now, now)
  }
  /// After a take-off, Stop, or a look at another app.
  mutating func forget() { said = nil }
}
