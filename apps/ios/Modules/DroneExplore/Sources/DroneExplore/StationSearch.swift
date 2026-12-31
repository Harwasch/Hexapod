/// On a sparse map allow new pictures to arrive between expansions.
/// A pause in tracking counts neither as a search nor as completion.
struct StationSearch {
  private var first: Double?
  private var next = -Double.infinity
  private var attempts = 0
  var widened: Bool { attempts > 0 }

  func ready(at now: Double) -> Bool { now.isFinite && now >= next }

  mutating func missed(at now: Double) -> Bool {
    guard ready(at: now) else { return false }
    first = first ?? now
    attempts += 1
    next = now + 3
    return attempts >= 8 && now - (first ?? now) >= 30
  }
}
