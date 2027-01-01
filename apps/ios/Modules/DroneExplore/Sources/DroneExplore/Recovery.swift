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
  /// Recorder only, after every route search failed. Report the first
  /// missing endpoint proof separately from a disconnected corridor.
  func routeFailure(from p: Point, home: Point, box: Point) -> String {
    for (name, q) in [("current", p), ("home", home)] {
      guard fits(q, box, checkBelow: false) else {
        let lo = Key(q - box), hi = Key(q + box)
        for x in lo.x...hi.x {
          for z in lo.z...hi.z {
            for y in lo.y...hi.y {
              let k = Key(x, y, z)
              if !open(k, lifting: false) {
                if !evidence.intact(k.tile) { return name + " missing tile" }
                if allowed[k.column] == false || lintels.contains(k.column) {
                  return name + " excluded"
                }
                return name + " " + String(describing: state(k))
              }
            }
          }
        }
        return name + " boundary"
      }
      if !fits(q, box) { return name + " obstacle below" }
    }
    return "connecting sweep"
  }
}
