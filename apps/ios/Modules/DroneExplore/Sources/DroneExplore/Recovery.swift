import DroneKit
import Foundation

/// Prefer cells close to the goal. In a broad aisle a breadth-first
/// expansion in every direction can exhaust the work budget before
/// reaching the far side of a single obstruction.
private struct Frontier {
  struct Entry {
    let key: Key
    let distance: Double
    let cost: Double
    func precedes(_ other: Self) -> Bool {
      if cost != other.cost { return cost < other.cost }
      if distance != other.distance { return distance < other.distance }
      return key < other.key
    }
  }
  let target: Point
  private var heap: [Entry] = []
  init(target: Point) { self.target = target }

  mutating func push(_ key: Key, steps: Int) {
    let distance = (key.centre - target).length
    let entry = Entry(key: key, distance: distance, cost: distance + Double(steps) * Key.size)
    var i = heap.count
    heap.append(entry)
    while i > 0 {
      let parent = (i - 1) / 2
      if !entry.precedes(heap[parent]) { break }
      heap[i] = heap[parent]
      i = parent
    }
    heap[i] = entry
  }

  mutating func pop() -> Key? {
    guard let first = heap.first else { return nil }
    let last = heap.removeLast()
    if !heap.isEmpty {
      var i = 0
      while i * 2 + 1 < heap.count {
        var child = i * 2 + 1
        if child + 1 < heap.count && heap[child + 1].precedes(heap[child]) { child += 1 }
        guard heap[child].precedes(last) else { break }
        heap[i] = heap[child]
        i = child
      }
      heap[i] = last
    }
    return first.key
  }
}

extension Volume {
  /// Search the finest cell centres with the same envelope, and
  /// independently sweep every segment before quoting a budget.
  func fineReturn(from p: Point, to home: Point, box: Point) -> [Point] {
    guard fits(p, box, checkBelow: false), fits(home, box) else { return [] }
    let first = Key(p)
    var parents = [Key: Key]()
    var queue = Frontier(target: home)
    var steps = [Key: Int]()
    var index = StationIndex(self)
    for k in [first] + Key.neighbours.map({ first + $0 }) where clear(p, k.centre, box) {
      parents[k] = k
      steps[k] = 0
      queue.push(k, steps: 0)
    }
    var closed = Set<Key>()
    while closed.count < 24000, var k = queue.pop() {
      guard closed.insert(k).inserted, let length = steps[k] else { continue }
      if (k.centre - home).length < 0.48, clear(k.centre, home, box) {
        var reverse = [home, k.centre]
        while let prev = parents[k], prev != k {
          k = prev
          reverse.append(k.centre)
        }
        var route = [Point]()
        while !reverse.isEmpty {
          let start = route.last ?? p
          guard let j = reverse.firstIndex(where: { clear(start, $0, box) }) else { return [] }
          route.append(reverse[j])
          reverse.removeSubrange(j...)
        }
        return route
      }
      for delta in Key.neighbours {
        let next = k + delta
        guard !closed.contains(next), length + 1 < (steps[next] ?? Int.max),
          index.fits(next.centre, box)
        else { continue }
        parents[next] = k
        steps[next] = length + 1
        queue.push(next, steps: length + 1)
      }
    }
    return []
  }
}

extension Volume {
  /// The ascent height is not the only place to inspect the pad. Try
  /// other observed heights before giving up the link to the launch.
  /// Every successful endpoint must still earn a separate descent proof.
  func approachRoute(from p: Point, home: Point, box: Point) -> [Point] {
    guard p.sane, home.sane, box.sane, box.min() > 0, box.max() < 2,
      pad.contains(Key(launch).column), fits(p, box, checkBelow: false)
    else { return [] }
    var candidates = [Point]()
    for y in [
      p.y, home.y, home.y + Key.size, home.y - Key.size,
      home.y + 2 * Key.size, home.y + 3 * Key.size,
    ] {
      let goal = Point(home.x, y, home.z)
      guard (0.65...2.2).contains(y - padHeight), !candidates.contains(goal),
        fits(goal, box)
      else { continue }
      if clear(p, goal, box) { return [goal] }
      candidates.append(goal)
    }
    // At most one fine search per picture, even on a sealed map.
    guard let goal = candidates.first else { return [] }
    return fineReturn(from: p, to: goal, box: box)
  }

  func alignPad(from p: Point, home: Point, box: Point) -> FlightWish? {
    guard let above = padApproach(from: p, home: home, box: box),
      (p - above).length >= 0.06, clear(above, p, box)
    else { return nil }
    let delta = above - p
    return .init(
      phase: .goHome, velocity: delta * min(0.8, 0.16 / delta.length), gimbalPitch: -0.12)
  }
}
