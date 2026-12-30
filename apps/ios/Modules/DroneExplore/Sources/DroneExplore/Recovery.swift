import Foundation

extension Volume {
  /// The 32 cm station lattice can miss a narrow passage. For a return
  /// only, also try the finest cell centres, keeping the same envelope.
  func fineReturn(from p: Point, to home: Point, box: Point) -> [Point] {
    guard fits(p, box, checkBelow: false), fits(home, box) else { return [] }
    let first = Key(p)
    var parents = [Key: Key]()
    var queue = [Key]()
    for k in [first] + Key.neighbours.map({ first + $0 }) where clear(p, k.centre, box) {
      parents[k] = k
      queue.append(k)
    }
    var seen = Set(queue)
    var index = 0
    while index < queue.count && index < 24000 {
      var k = queue[index]
      index += 1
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
        if seen.insert(next).inserted && fits(next.centre, box) {
          parents[next] = k
          queue.append(next)
        }
      }
    }
    return []
  }
}
