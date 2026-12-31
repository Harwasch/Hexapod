/// Include alignment, pauses and failed yaw commands in a single visit.
/// A map update has no authority to restart this clock.
struct LookLimit {
  private var started: Double?
  private(set) var skipped: Point?
  private var until = -Double.infinity

  mutating func begin(at now: Double) { started = now }

  mutating func abandon(_ point: Point, at now: Double) -> Bool {
    guard let started, started.isFinite, now.isFinite, now - started >= 8 else { return false }
    self.started = nil
    skipped = point
    until = now + 18
    return true
  }

  func exclude(at now: Double) -> [Point] {
    guard now < until, let skipped else { return [] }
    return [skipped]
  }
}
