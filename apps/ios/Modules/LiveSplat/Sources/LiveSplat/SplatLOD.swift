import Foundation

struct SplatView: Sendable {
  let eye, right, up: SIMD3<Float>
  var back: SIMD3<Float>
  let focal, size: SIMD2<Float>
  let far: Float

  func needsSort(after old: Self) -> Bool {
    let movement = eye - old.eye
    return meshDot(movement, movement) > 0.02 * 0.02
      || meshDot(back, old.back) < cos(Float.pi / 180)
      || meshDot(up, old.up) < cos(Float.pi / 180)
      || size != old.size || focal != old.focal
  }

  /// Sphere against each plane, including splat support at chunk boundaries.
  func error(_ node: SplatTree.Node) -> Float? {
    let offset = node.center - eye
    let depth = -meshDot(offset, back)
    let r = node.radius + node.padding
    guard depth + r >= 0.02, depth - r <= far,
      abs(meshDot(offset, right)) * focal.x <= depth + r * sqrt(1 + focal.x * focal.x),
      abs(meshDot(offset, up)) * focal.y <= depth + r * sqrt(1 + focal.y * focal.y)
    else { return nil }
    return node.error * 0.5 * size.y * focal.y / max(0.02, depth - node.radius)
  }
}

struct SplatBudget {
  let capacity: Int
  private(set) var target: Int
  private var fast = 0
  static let frame = 1.0 / 60

  init(capacity: Int) {
    self.capacity = capacity
    target = capacity
  }

  // Two independently readable (packed + order) slots, ping-pong uint2
  // key/index pairs, and 16 histogram counts per group plus global bases.
  static func bytes(_ n: Int) -> Int { 88 * n + 64 * ((n + 255) / 256 + 1) }

  static func capacity(available: Int, maxBuffer: Int) -> Int {
    let spend = min(available / 2, available - (256 << 20))
    return max(0, min((spend - 128) / 89, 2 * (maxBuffer / 32), Int(UInt32.max) / 2))
  }

  mutating func record(seconds: Double, drawn: Int) {
    guard seconds > 0, drawn > 0 else { return }
    if seconds > Self.frame {
      target = min(capacity, max(131072, min(target, drawn) * 3 / 4))
      fast = 0
    } else if seconds < Self.frame * 0.75 {
      fast += 1
      if fast >= 30 {
        target = min(capacity, target + target / 4)
        fast = 0
      }
    } else {
      fast = 0
    }
  }
}

struct SplatSelection: Sendable {
  var ids = [Int]()
  var count = 0
}

extension SplatTree {
  /// A frontier always represents every visible branch once. Reject an
  /// unaffordable expansion as a unit and keep trying cheaper siblings.
  func select(_ camera: SplatView, budget: Int) -> SplatSelection {
    guard let root = camera.error(nodes[0]), nodes[0].count <= budget else { return .init() }
    var chosen = Array(repeating: false, count: nodes.count)
    var count = nodes[0].count
    var heap = [(id: Int, pixels: Float)]()
    func choose(_ id: Int, _ pixels: Float) {
      chosen[id] = true
      guard pixels > 1, !nodes[id].children.isEmpty else { return }
      var i = heap.count
      heap.append((id,pixels))
      while i > 0, heap[(i-1)/2].pixels < pixels {
        heap.swapAt(i,(i-1)/2)
        i = (i-1)/2
      }
    }
    choose(0,root)
    var visible = [(Int,Float)]()
    while !heap.isEmpty {
      let node = heap[0].id
      heap.swapAt(0,heap.count-1)
      heap.removeLast()
      var i = 0
      while 2*i+1 < heap.count {
        var j = 2*i+1
        if j+1 < heap.count && heap[j+1].pixels > heap[j].pixels { j += 1 }
        if heap[j].pixels <= heap[i].pixels { break }
        heap.swapAt(i,j)
        i = j
      }
      visible.removeAll(keepingCapacity: true)
      var next = count - nodes[node].count
      for child in nodes[node].children {
        guard let pixels = camera.error(nodes[child]) else { continue }
        visible.append((child,pixels))
        next += nodes[child].count
      }
      guard next <= budget else { continue }
      count = next
      chosen[node] = false
      for (child,pixels) in visible { choose(child,pixels) }
    }
    // Stable input order independent of the priority in which nodes refined.
    return SplatSelection(ids: chosen.indices.filter { chosen[$0] }, count: count)
  }
}

/// Guarded by the renderer lock. A sort owns the inactive geometry/order
/// pair until GPU completion. Earlier draws may still be reading either slot.
struct SplatFlights {
  private var readers = [0, 0]
  private(set) var current: Int?
  private var sorted: SplatView?
  private var writer: Int?
  private(set) var blocked = false
  var ready: Bool { current != nil }

  mutating func begin(_ camera: SplatView) -> Int? {
    blocked = false
    guard writer == nil, sorted.map({ camera.needsSort(after: $0) }) ?? true else { return nil }
    let slot = current == 0 ? 1 : 0
    guard readers[slot] == 0 else { blocked = true; return nil }
    writer = slot
    return slot
  }

  mutating func finish(_ camera: SplatView, success: Bool) {
    if success {
      current = writer
      sorted = camera
    }
    writer = nil
  }

  mutating func acquire() -> Int? {
    if let current { readers[current] += 1 }
    return current
  }

  mutating func release(_ slot: Int) { readers[slot] -= 1 }
}
