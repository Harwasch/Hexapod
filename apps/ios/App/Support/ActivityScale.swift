import Foundation

/// Times are absolute seconds. Day and month boundaries use the phone's
/// calendar, including short, long and repeated wall-clock hours.
struct ActivityScale: Equatable, Sendable {
  let lower, upper: Double
  private(set) var first, span: Double
  var last: Double { first + span }
  var total: Double { upper - lower }

  init(now: Date = Date(), calendar: Calendar = .current) {
    upper = now.timeIntervalSince1970
    lower = calendar.date(byAdding: .year, value: -1, to: now)?.timeIntervalSince1970 ?? upper - 365 * 86400
    first = calendar.date(byAdding: .day, value: -7, to: now)?.timeIntervalSince1970 ?? upper - 7 * 86400
    span = upper - first
  }

  mutating func set(start: Double, duration: Double) {
    guard start.isFinite, duration.isFinite else { return }
    span = min(total, max(6, duration))
    first = min(upper - span, max(lower, start))
  }

  func position(_ time: Double) -> Double { (time - first) / span }
  func time(_ fraction: Double) -> Double { first + span * min(1, max(0, fraction)) }
  mutating func fit() { set(start: lower, duration: total) }
  mutating func pan(_ fraction: Double) { set(start: first - span * fraction, duration: span) }
  mutating func reveal(_ time: Double) {
    if time < first || time > last { set(start: time - span / 2, duration: span) }
  }
  mutating func zoom(_ factor: Double, at anchor: Double) {
    guard factor.isFinite, factor > 0 else { return }
    let duration = min(total, max(6, span / factor))
    set(start: time(anchor) - duration * anchor, duration: duration)
  }
  mutating func select(from a: Double, to b: Double) {
    let left = time(min(a, b)), right = time(max(a, b))
    set(start: left, duration: right - left)
  }

  /// Leave the cursor its own pixels even for a zero-duration scan at Now.
  func scanBar(_ visit: ClosedRange<Double>, width: Double, compact: Bool) -> ClosedRange<Double>? {
    guard width > 3, visit.upperBound >= first, visit.lowerBound <= last else { return nil }
    let edge = width - 3
    let minimum = min(edge, compact ? 11.0 : 5.0)
    let left = min(edge - minimum, max(0, position(visit.lowerBound) * width))
    return left...min(edge, max(left + minimum, position(visit.upperBound) * width))
  }

  /// Half-open buckets. Only the last bucket also owns the right endpoint.
  func histogram(_ starts: [Double], width: Double) -> [Int] {
    let count = Int(min(4096, max(1, width / 3)))
    var bins = [Int](repeating: 0, count: count)
    for t in starts where t >= first && t <= last {
      bins[min(count - 1, Int(position(t) * Double(count)))] += 1
    }
    return bins
  }

  func hit(_ x: Double, width: Double, starts: [Double]) -> Double {
    let width = max(1, width)
    let raw = time(x / width)
    var nearest = raw, distance = span * 9 / width
    for t in starts + [upper] where t >= first && t <= last && abs(raw - t) < distance {
      nearest = t
      distance = abs(raw - t)
    }
    return nearest
  }

  enum Drag { case seek, pan, range }
  func drag(x: Double, y: Double, width: Double, cursor: Double, hasActivity: Bool) -> Drag {
    if y >= 29 && y < 53 && hasActivity { return .range }
    if y < 29 || span == total || abs(position(cursor) * width - x) < 23 { return .seek }
    return .pan
  }

  struct Tick: Identifiable, Sendable {
    let id: Double
    let label: String
    let midnight: Bool
  }
  func ticks(width: Double, calendar: Calendar = .current) -> [Tick] {
    let day = 86400
    let scales = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600,
      7200, 10800, 21600, 43200, day, 2 * day, 7 * day, 14 * day, 30 * day,
      60 * day, 90 * day, 180 * day]
    let step = scales.first { Double($0) * width / span > ($0 < 60 ? 62 : 39) } ?? 180 * day
    let start = Date(timeIntervalSince1970: first)
    let component: Calendar.Component
    let stride: Int
    var date: Date
    if step >= 30 * day {
      component = .month
      stride = step / (30 * day)
      date = calendar.dateInterval(of: .year, for: start)?.start ?? start
    } else if step >= day {
      component = .day
      stride = step / day
      date = calendar.startOfDay(for: start)
    } else {
      component = .second
      stride = step
      let morning = calendar.startOfDay(for: start)
      let offset = floor(start.timeIntervalSince(morning) / Double(step)) * Double(step)
      date = morning.addingTimeInterval(offset)
    }
    let format = DateFormatter()
    format.calendar = calendar
    format.timeZone = calendar.timeZone
    var result = [Tick]()
    for _ in 0..<256 {
      let t = date.timeIntervalSince1970
      if t > last { break }
      if t >= first {
        let midnight = calendar.startOfDay(for: date) == date
        format.dateFormat = step >= day || midnight ? "MMM d" : step < 60 ? "HH:mm:ss" : "HH:mm"
        result.append(Tick(id: t, label: format.string(from: date), midnight: midnight))
      }
      guard let next = calendar.date(byAdding: component, value: stride, to: date), next > date else { break }
      date = next
    }
    return result
  }
}
