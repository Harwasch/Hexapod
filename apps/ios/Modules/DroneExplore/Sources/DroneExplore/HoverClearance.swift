import Foundation

/// A landing or a mandatory return still uses the live proof. This
/// forecast only vetoes discretionary camera positions and waypoints.
struct HoverClearance {
  private struct Distribution {
    // Ceil to centimetres, including an overflow bin for unusable fixes.
    private var counts = [Int](repeating: 0, count: 1002)
    private var count = 0

    mutating func add(_ metres: Double) -> Double {
      counts[Int(min(1001, ceil(metres * 100)))] += 1
      count += 1
      var rank = count - count / 10
      for i in counts.indices {
        rank -= counts[i]
        if rank <= 0 { return Double(i) / 100 }
      }
      return .infinity
    }
  }

  private var horizontal = Distribution()
  private var vertical = Distribution()
  private var last = -Double.infinity
  private(set) var p90 = Point.zero
  private(set) var current = Point.zero
  private var recent = [Point]()
  private var nextRetreat = -Double.infinity
  private var growingUntil = -Double.infinity
  private var low = Point.zero

  mutating func sample(_ box: Point, picture: Double) {
    guard picture.isFinite, picture > last, box.sane, box.min() > 0 else { return }
    let h = horizontal.add(max(box.x, box.z))
    p90 = Point(h, vertical.add(box.y), h)
    if picture - last > 0.5 { low = box }
    // Keep a short memory of a widening footprint even if the next
    // picture happens to be a little fresher.
    if (box - low).max() >= 0.02 {
      growingUntil = picture + 0.5
      low = box
    }
    for i in 0..<3 { low[i] = min(low[i] + 0.005 * (picture - last), box[i]) }
    current = box
    last = picture
  }

  func required(over minimum: Point) -> Point {
    var size = minimum
    for i in 0..<3 { size[i] = max(size[i], current[i], p90[i]) }
    return size
  }

  mutating func remember(_ p: Point, in map: Volume) {
    guard current.min() > 0, p.sane,
      recent.last.map({ ($0 - p).length >= Key.size }) ?? true,
      map.fits(p, required(over: .zero))
    else { return }
    if recent.count == 16 { recent.removeFirst() }
    recent.append(p)
  }

  /// Start backing out before the final half-voxel of slack disappears.
  /// A remembered location supplies no evidence. Recheck the whole
  /// segment and its return connection in the current map.
  mutating func retreat(
    from p: Point, toward back: Point, in map: Volume, now: Double
  ) -> Point? {
    let box = required(over: .zero)
    guard now >= nextRetreat, now <= growingUntil, now >= last, !recent.isEmpty,
      map.fits(p, box), !map.fits(p, box + Key.size / 2)
    else { return nil }
    var best: Point?
    var room = 0.0
    for q in recent.reversed() {
      let distance = (q - p).length
      guard distance >= Key.size, distance <= 1.5,
        map.fits(q, box + Key.size / 2),
        map.clear(p, q, box), map.clear(q, p, box), map.clear(q, back, box)
      else { continue }
      let spare = map.spareRoom(at: q, box: box)
      if spare > room {
        best = q
        room = spare
      }
    }
    if best != nil { nextRetreat = now + 4 }
    return best
  }
}

extension Volume {
  /// Compare room in quarter-voxel steps, capped at one metre of spare air.
  func spareRoom(at p: Point, box: Point) -> Double {
    var lo = 0, hi = 26
    while hi > lo + 1 {
      let mid = (lo + hi) / 2
      if fits(p, box + Double(mid) * Key.size / 4) { lo = mid } else { hi = mid }
    }
    return Double(lo) * Key.size / 4
  }
}
