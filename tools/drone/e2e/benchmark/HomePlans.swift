import DroneKit
import Foundation

// Installed only in the disposable Linux simulator and replay packages.
// The rectangular confirmed lot can contain solid cutouts and closed stairs.
public struct HomePlan {
  enum Shape { case suite, left, right, gallery, twins, tandem, stairs, bend }
  struct Spec {
    let shape: Shape
    let width, depth, height, extensionLength: Double
    let furniture: Int
    let plain: Bool
    init(
      _ shape: Shape, _ width: Double, _ depth: Double, _ height: Double,
      _ extensionLength: Double, _ furniture: Int, _ plain: Bool
    ) {
      self.shape = shape
      self.width = width
      self.depth = depth
      self.height = height
      self.extensionLength = extensionLength
      self.furniture = furniture
      self.plain = plain
    }
  }

  // In order by homes:N. Each block of eight varies the adjacency, proportions,
  // amount of furniture and texture. Seeds jitter furnishings, never the walls.
  static let specs: [Spec] = [
    .init(.suite, 3.2, 2.5, 2.35, 3.8, 1, true),
    .init(.left, 5.6, 4.2, 2.8, 4.6, 5, false),
    .init(.gallery, 4.8, 3.6, 2.4, 9.6, 3, true),
    .init(.twins, 7.5, 8, 3.4, 4.2, 12, false),
    .init(.tandem, 4, 5, 2.6, 7.4, 4, false),
    .init(.stairs, 5.2, 4.4, 2.7, 5, 6, true),
    .init(.right, 6.6, 3.8, 2.3, 5.3, 6, false),
    .init(.bend, 6, 5.8, 3, 8, 4, true),

    .init(.right, 4.8, 4, 2.35, 4.8, 2, true),
    .init(.stairs, 6.2, 5, 3.1, 4.6, 8, false),
    .init(.tandem, 3.6, 6.2, 2.4, 8.6, 5, true),
    .init(.suite, 7.4, 7, 3.6, 3.2, 11, false),
    .init(.bend, 5, 4, 2.8, 10, 6, false),
    .init(.left, 6.8, 5, 2.6, 5.4, 7, true),
    .init(.twins, 5.4, 4.6, 2.5, 4.4, 3, false),
    .init(.gallery, 3.2, 3, 2.3, 12, 1, false),

    .init(.gallery, 5, 6, 3, 11, 7, false),
    .init(.tandem, 5.4, 3, 2.35, 7, 2, true),
    .init(.left, 4.6, 4.8, 2.7, 4.7, 4, false),
    .init(.suite, 3, 3.2, 2.4, 4.4, 1, false),
    .init(.twins, 6, 5.2, 2.9, 5, 9, true),
    .init(.right, 7, 7.8, 3.5, 4, 12, true),
    .init(.bend, 5.8, 4.6, 2.4, 9, 5, false),
    .init(.stairs, 4.6, 4, 2.6, 5.2, 3, true),

    .init(.bend, 7.2, 5, 3.2, 7.5, 8, true),
    .init(.twins, 7.8, 7.4, 2.5, 4.8, 10, false),
    .init(.stairs, 5.8, 3.5, 2.4, 4.8, 5, false),
    .init(.gallery, 3.6, 4.2, 2.6, 8.5, 2, true),
    .init(.suite, 6, 6.4, 3.1, 5, 9, true),
    .init(.right, 5.6, 5.2, 2.8, 5, 6, false),
    .init(.tandem, 4.6, 4, 2.7, 9.2, 4, false),
    .init(.left, 6.2, 6, 2.35, 5.6, 11, true),
  ]

  public let world: SimulatedWorld
  public let doors: [SIMD3<Double>]
  public let areas: [Double]
  public let count: Int
  public let shape: String

  public init(_ seed: UInt64) throws {
    guard (9...40).contains(seed) else { throw DroneFailure.refused("Unknown homes plan") }
    let s = Self.specs[Int(seed) - 9]
    shape = String(describing: s.shape)
    let w = s.width / 2
    let d = s.depth / 2
    let h = s.height
    let far = -d - 0.12 - s.extensionLength
    var rng = Noise(state: seed)
    var shapes = [SimBox]()
    var openings = [V]()
    var rooms = [s.width * s.depth]
    let wall: SimBox.Finish = s.plain ? .blank : .plaster
    func add(_ a: V, _ b: V, _ finish: SimBox.Finish, _ tint: Int = 0xe9dfce) {
      shapes.append(SimBox(a, b, finish, tint))
    }
    add([-w, -0.15, far], [w, 0, d], .oak, 0xb58961)
    add([-w, h, far], [w, h + 0.12, d], wall)
    add([-w - 0.12, 0, far], [-w, h, d], wall)
    add([w, 0, far], [w + 0.12, h, d], wall)
    add([-w, 0, far - 0.12], [w, h, far], wall)
    // A real pane between the sill and lintel, solid for collision.
    let pane = min(w * 0.55, 1.55)
    add([-w, 0, d], [-pane, h, d + 0.12], wall)
    add([pane, 0, d], [w, h, d + 0.12], wall)
    add([-pane, 0, d], [pane, 0.9, d + 0.12], wall)
    add([-pane, 0.9, d], [pane, 2.1, d + 0.12], .glass, 0x93bcd0)
    add([-pane, 2.1, d], [pane, h, d + 0.12], wall)

    func partition(_ z: Double, _ centres: [Double]) {
      var x = -w
      for u in centres {
        openings.append([u, 1, z])
        add([x, 0, z - 0.12], [u - 0.6, h, z], wall)
        add([u - 0.6, 2.1, z - 0.12], [u + 0.6, h, z], wall)
        x = u + 0.6
      }
      add([x, 0, z - 0.12], [w, h, z], wall)
    }
    let end = -d - 0.12
    let length = s.extensionLength
    switch s.shape {
    case .suite:
      partition(-d, [0])
      rooms.append(s.width * length)
    case .left, .right:
      let side = s.shape == .left ? -1.0 : 1.0
      partition(-d, [side * w / 2])
      let x = side < 0 ? 0 : -w
      add([x, 0, far], [x + w, h, end], wall)
      rooms.append(w * length)
    case .gallery, .bend:
      let r = 0.85
      partition(-d, [0])
      let turn = s.shape == .bend ? 2.3 : 0
      add([-w, 0, far], [-r, h, end], wall)
      add([r, 0, far + turn], [w, h, end], wall)
      rooms.append(2 * r * length + (w - r) * turn)
    case .twins:
      partition(-d, [-w / 2, w / 2])
      add([-0.06, 0, far], [0.06, h, end], wall)
      rooms += Array(repeating: (w - 0.06) * length, count: 2)
    case .tandem:
      partition(-d, [-0.52])
      partition(end - (length - 0.12) / 2, [0.52])
      rooms += Array(repeating: w * (length - 0.12), count: 2)
    case .stairs:
      partition(-d, [-0.65])
      // The entire stairwell is a closed volume including the space above treads.
      add([w - 1.25, 0, far], [w, h, far + 3.6], .oak, 0x916444)
      rooms.append(s.width * length - 1.25 * 3.6)
    }
    // Four different rear-room terminations per topology: straight wall,
    // a recessed bay, a partial return wall, or an offset corner pier.
    // All are beyond the last doorway. In the narrow gallery the recess
    // faces the hall, with at least 1.25 m still open across its end.
    let centre: Double
    switch s.shape {
    case .left, .twins, .stairs: centre = -w / 2
    case .right: centre = w / 2
    default: centre = 0
    }
    let span = s.shape == .gallery || s.shape == .bend ? 0.85 : (centre == 0 ? w : w / 2 - 0.08)
    let left = centre - span
    let right = centre + span
    switch (seed - 9) / 8 {
    case 1:
      let width = min(0.45, 0.24 * span)
      for x in [left, right - width] {
        add([x, 0, far], [x + width, h, far + 0.45], wall)
      }
      rooms[1 + (s.shape == .tandem ? 1 : 0)] -= 2 * width * 0.45
    case 2:
      add([left, 0, far + 1.1], [centre - 0.42, h, far + 1.22], wall)
      rooms[1 + (s.shape == .tandem ? 1 : 0)] -= (span - 0.42) * 0.12
    case 3:
      add([right - 0.32, 0, far], [right, h, far + 0.85], wall)
      rooms[1 + (s.shape == .tandem ? 1 : 0)] -= 0.32 * 0.85
    default: break
    }
    for i in shapes.indices { shapes[i].structural = true }
    // Furnish the perimeter, leaving the spin and the approach to each door clear.
    // Shuffle a fixed set of bays so dense rooms cannot lose pieces to retries.
    var bays = [V]()
    for side in [-1.0, 1.0] {
      for z in stride(from: -d + 0.65, through: d - 0.48, by: 0.92) {
        bays.append([side * (w - min(0.28, w - 1.36)), 0, z])
      }
    }
    let before = shapes.count
    while shapes.count < before + s.furniture && !bays.isEmpty {
      let i = min(bays.count - 1, Int((1 + rng.sample()) * 0.5 * Double(bays.count)))
      let p = bays.remove(at: i)
      let height = [0.46, 0.76, 1.78][shapes.count % 3] + 0.05 * rng.sample()
      let half = V(min(0.28, w - 1.36), 0, 0.34 + 0.06 * rng.sample())
      let box = SimBox(
        p - half, p + half + V(0, height, 0),
        height < 0.6 ? .textile : .oak, height < 0.6 ? 0x56756d : 0x985f37)
      if openings.contains(where: {
        box.intersects(
          from: $0 - V(0, 0, 0.55), to: $0 + V(0, 0, 0.55),
          halfExtents: V(0.36, 1, 0.36))
      }) {
        continue
      }
      shapes.append(box)
    }
    count = shapes.count - before
    let hull = SimulatedWorld.profile.halfExtents + 0.08
    func passes(_ a: V, _ b: V) -> Bool {
      !shapes.dropFirst().contains { $0.intersects(from: a, to: b, halfExtents: hull) }
    }
    guard rooms.allSatisfy({ (8...60).contains($0) }),
      shapes.allSatisfy({ ($0.high - $0.low).min() > 0 }),
      count == s.furniture, passes([0, 0.06, 0], [0, 1.38, 0]),
      openings.allSatisfy({ passes($0 - V(0, 0, 0.65), $0 + V(0, 0, 0.65)) })
    else { throw DroneFailure.refused("Implausible homes plan \(seed)") }
    areas = rooms
    doors = openings
    world = SimulatedWorld(
      plan: seed, boxes: shapes, first: openings[0],
      space: ScanSpace(
        outline: [[-w, far], [w, far], [w, d], [-w, d]], floor: 0, ceiling: h, throughDoorways: true
      ))
  }
}

extension SimulatedWorld {
  // Keep the indoor sensor family. The saved plan number identifies the layout.
  fileprivate init(plan: UInt64, boxes: [SimBox], first: V, space: ScanSpace) {
    seed = plan
    home = 1
    self.boxes = boxes
    self.space = space
    doorway = first
  }
}
