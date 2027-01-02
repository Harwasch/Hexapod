import DroneKit
import Foundation

typealias V = SIMD3<Double>

struct Noise: Sendable {
  var state: UInt64
  mutating func sample() -> Double {
    state &+= 0x9e37_79b9_7f4a_7c15
    var x = state
    x = (x ^ (x >> 30)) &* 0xbf58_476d_1ce4_e5b9
    x = (x ^ (x >> 27)) &* 0x94d0_49bb_1331_11eb
    return Double((x ^ (x >> 31)) >> 11) / 4_503_599_627_370_496 - 1
  }
}

public struct SimBox: Sendable, Equatable {
  public enum Finish: Sendable {
    case wire, plaster, blank, oak, textile, glass, brass, enamel, art, turf, stone, light
  }
  public let low, high: SIMD3<Double>
  public let finish: Finish
  let tint: V

  init(_ low: V, _ high: V, _ finish: Finish, _ tint: Int) {
    self.low = low
    self.high = high
    self.finish = finish
    self.tint = V(Double(tint >> 16), Double(tint >> 8 & 255), Double(tint & 255))
  }

  public func distance(from p: SIMD3<Double>, halfExtents h: SIMD3<Double> = .zero) -> Double {
    let d = V(
      max(0, low.x - p.x, p.x - high.x) - h.x, max(0, low.y - p.y, p.y - high.y) - h.y,
      max(0, low.z - p.z, p.z - high.z) - h.z
    ).clamped(lowerBound: .zero, upperBound: .init(repeating: .infinity))
    return (d * d).sum().squareRoot()
  }

  /// Exact segment against the Minkowski sum, including grazing a thin edge.
  public func intersects(
    from a: SIMD3<Double>, to b: SIMD3<Double>,
    halfExtents h: SIMD3<Double> = .zero
  ) -> Bool {
    var enter = 0.0
    var exit = 1.0
    for i in 0..<3 {
      let d = b[i] - a[i]
      let l = low[i] - h[i] - a[i]
      let r = high[i] + h[i] - a[i]
      guard d.isFinite, l.isFinite, r.isFinite, h[i] >= 0 else { return true }
      if d == 0 {
        if l > 0 || r < 0 { return false }
      } else {
        enter = max(enter, (d > 0 ? l : r) / d)
        exit = min(exit, (d > 0 ? r : l) / d)
        if exit < enter { return false }
      }
    }
    return true
  }
}

/// Metres, +Y up, front wall at negative Z. Home numbers wrap every eight.
public struct SimulatedWorld: Sendable {
  public static let lens = Lens(fx: 0.55, fy: 0.55 * 16 / 9, cx: 0.5, cy: 0.5, calibrated: true)
  public static let profile: DroneProfile = {
    var profile = DroneProfile(
      model: "Simulated", simulated: true,
      halfExtents: DroneProfile.neo2HalfExtents, lens: lens, gimbalRange: -1.48...1.05,
      // At 3 m/s the model needs 1.05 m to react and 3.75 m to brake at 1.2 m/s².
      // Retain the outdoor residual floor. Door gusts apply acceleration separately.
      fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32,
        takeOffSeconds: 2.3),
      flightSeconds: 720, speedCap: 3, wind: 0.45)
    profile.rotorDrag = Draught.nominal
    return profile
  }()
  public let home: Int
  public let seed: UInt64
  /// Quiet walls and soft light, for people to look at. The speckled ones are for finding a place in
  /// pictures.
  public var calm = false
  public internal(set) var slope = 0.0
  public internal(set) var wind = SIMD3<Double>.zero
  var draught: (start: Double, velocity: V)?
  public internal(set) var launch = Pose(position: .init(0, SimulatedWorld.profile.halfExtents.y, 0), rotation: .init(0, 0, 0, 1))
  public let space: ScanSpace
  public let doorway: SIMD3<Double>?
  public internal(set) var boxes: [SimBox]
  /// A real room instead of made-up boxes.
  public internal(set) var scanned: ScannedRoom?
  private var door: SimBox?
  var vehicle: SimBox?
  private var person: SimBox?

  public init(home: Int = 0, seed: UInt64 = 1) {
    let id = home & 7
    self.home = id
    self.seed = seed
    var rng = Noise(state: seed &+ UInt64(id))
    let w = [2.6, 2.2, 3.2, 2.4, 2.8, 2.3, 3.1, 3.5][id] + 0.15 * rng.sample()
    let d = [2.2, 3.2, 2.4, 2.0, 2.5, 2.6, 2.3, 3.1][id] + 0.15 * rng.sample()
    let h = id == 7 ? 3.8 : 2.7 + 0.2 * rng.sample()
    let split = [1, 2, 3, 5, 6].contains(id)
    let far = -d - (split ? (id == 1 ? 4 : 2.8) : 0)
    let accent = [0x327775, 0xc05e38, 0x416787, 0x9b6942, 0x4a705a, 0xb36c54, 0x45526d, 0x739252][
      id]
    var shapes: [SimBox] = []
    func add(_ a: V, _ b: V, _ f: SimBox.Finish, _ color: Int) {
      shapes.append(SimBox(a, b, f, color))
    }
    let yard = id == 7
    let wall: SimBox.Finish = yard ? .oak : .plaster
    let top = yard ? 1.8 : h
    let lime = yard ? 0xa07a53 : 0xe9dfce
    add(V(-w, -0.15, far), V(w, 0, d), yard ? .turf : .oak, yard ? 0x849357 : 0xc89469)
    if !yard { add(V(-w, h, far), V(w, h + 0.12, d), .plaster, 0xfff9ef) }
    add(V(-w - 0.12, 0, far), V(-w, top, d), wall, lime)
    add(V(w, 0, far), V(w + 0.12, top, d), id == 4 ? .glass : wall, id == 4 ? 0x96c4ca : lime)
    add(V(-w, 0, d), V(w, top, d + 0.12), wall, lime)
    add(V(-w, 0, far - 0.12), V(w, top, far), id == 5 ? .blank : wall, lime)
    let x = id == 2 ? -1.2 : (id == 6 ? 1.1 : 0.0)
    doorway = split ? V(x, 1, -d) : nil
    if split {
      add(V(-w, 0, -d - 0.12), V(x - 0.73, h, -d), wall, lime)
      add(V(x + 0.73, 0, -d - 0.12), V(w, h, -d), wall, lime)
      add(V(x - 0.73, 2.24, -d - 0.12), V(x + 0.73, h, -d), wall, lime)
      if id == 3 { add(V(x - 0.73, 0, -d - 0.10), V(x + 0.73, 2.24, -d), .oak, accent) }
      if id == 1 {
        for side in [-1.0, 1.0] {
          add(
            V(min(side * w, side * 0.94), 0, far), V(max(side * w, side * 0.94), h, -d - 0.12),
            wall, lime)
        }
      } else if id == 5 {
        for a in [-w, w - 0.02] { add(V(a, 0, far), V(a + 0.02, h, -d - 0.12), .blank, 0xf3ede6) }
      } else if id == 6 {
        for i in 0..<6 {
          let t = Double(i)
          add(V(-w, 0, far + t * 0.32), V(0, 1.08 - t * 0.18, far + (t + 1) * 0.32), .oak, 0xa77c5d)
        }
      } else {
        add(V(-w, 0, far), V(w, 0.85, far + 0.55), .oak, accent)
      }
    }
    // In the split level the right bay is the doorway. Hang the print in the far room.
    let back = split && id != 6 ? -d : far
    // A framed print, a floating shelf and individually coloured books.
    add(V(0.84, 0.98, back), V(1.96, 1.94, back + 0.04), .enamel, 0x343136)
    add(V(0.89, 1.03, back + 0.04), V(1.91, 1.89, back + 0.05), .art, accent)
    add(V(-w, 0.86, -1.1), V(-w + 0.33, 0.92, 1.0), .oak, 0x875439)
    for i in 0..<15 {
      let z = -1 + Double(i) * 0.08
      add(
        V(-w + 0.02, 0.92, z), V(-w + 0.26, 1.22 + 0.08 * rng.sample(), z + 0.075), .enamel,
        [accent, 0xcba16c, 0x683b39, 0xe3ceac, 0x334048][Int((rng.sample() + 1) * 2.5)])
    }
    let a = w - 1.12
    let b = d - 1.84
    add(V(a, 0.74, b), V(w - 0.16, 0.81, b + 1.50), .oak, 0x905839)
    for u in [a + 0.07, w - 0.27] {
      for v in [b + 0.06, b + 1.4] {
        add(V(u, 0, v), V(u + 0.035, 0.74, v + 0.035), .brass, 0x453e35)
      }
    }
    if !yard {
      add(V(a + 0.46, 1.91, b + 0.71), V(a + 0.48, h, b + 0.73), .brass, 0x392d23)
      add(V(a + 0.26, 1.78, b + 0.51), V(a + 0.68, 1.95, b + 0.93), .light, 0xffc464)
      add(V(-w + 0.22, 0, d - 0.94), V(0.61, 0.48, d - 0.08), .textile, accent)
      add(V(-w + 0.22, 0.48, d - 0.32), V(0.61, 0.93, d - 0.08), .textile, accent)
      add(V(-1.15, 0.94, d - 0.045), V(0.7, 2.14, d), .glass, 0xa8cbd2)
      for u in [-1.16, -0.25, 0.66] {
        add(V(u, 0.93, d - 0.06), V(u + 0.05, 2.15, d), .enamel, 0x3e433e)
      }
    } else {
      for i in 0..<5 {
        let z = far + 0.45 + Double(i) * 0.76
        add(V(w - 0.78, 0, z), V(w - 0.09, 0.95 + 0.3 * rng.sample(), z + 0.72), .turf, 0x437049)
      }
    }
    boxes = shapes
    space = ScanSpace(
      outline: [.init(-w, far), .init(w, far), .init(w, d), .init(-w, d)],
      floor: 0, ceiling: h, throughDoorways: split)
  }

  /// Home 2 as a place somebody lives in, for people to watch. Nothing stands in the middle, where
  /// the drone starts.
  public mutating func furnish() {
    guard home == 2, let far = boxes.first?.low.z else { return }
    let w = space.outline[2].x
    let d = space.outline[2].y
    var rng = Noise(state: seed &+ 77)
    var more: [SimBox] = []
    func add(_ a: V, _ b: V, _ f: SimBox.Finish, _ color: Int) { more.append(SimBox(a, b, f, color)) }
    func plant(_ x: Double, _ z: Double, _ height: Double) {
      add(V(x - 0.16, 0, z - 0.16), V(x + 0.16, 0.34, z + 0.16), .enamel, 0xd9cdb8)
      add(V(x - 0.015, 0.34, z - 0.015), V(x + 0.015, height - 0.2, z + 0.015), .oak, 0x6b4a31)
      for i in 0..<16 {
        let a = Double(i) * 2.4
        let r = 0.06 + 0.15 * abs(rng.sample())
        let y = 0.55 + (height - 0.6) * (Double(i) + 0.5) / 16
        let c = V(x + r * cos(a), y, z + r * sin(a))
        add(
          c - V(0.09, 0.025, 0.07), c + V(0.09, 0.025, 0.07), .turf,
          [0x5f8a4e, 0x7ba35c, 0x47703f][i % 3])
      }
    }
    func cushion(_ x: Double, _ y: Double, _ z: Double, _ color: Int) {
      add(V(x, y, z), V(x + 0.42, y + 0.34, z + 0.12), .textile, color)
    }
    // The living room: a rug with a border, a low table, cushions on the sofa, chairs at the table.
    add(V(-2.55, 0, 0.45), V(0.55, 0.006, d - 0.98), .textile, 0xb4553a)
    add(V(-2.47, 0, 0.53), V(0.47, 0.009, d - 1.06), .textile, 0xe8dcc6)
    add(V(-1.95, 0.36, 0.72), V(-0.95, 0.41, 1.22), .oak, 0xa26a3f)
    for x in [-1.9, -1.04] {
      for z in [0.76, 1.14] { add(V(x, 0, z), V(x + 0.04, 0.36, z + 0.04), .brass, 0x453e35) }
    }
    add(V(-1.6, 0.41, 0.86), V(-1.3, 0.44, 1.06), .enamel, 0x2f5d62)
    add(V(-1.2, 0.41, 0.9), V(-1.11, 0.52, 0.99), .enamel, 0xf2e6d0)
    cushion(-2.85, 0.48, d - 0.46, 0xd98a3d)
    cushion(-2.4, 0.48, d - 0.46, 0xe8dcc6)
    cushion(0.1, 0.48, d - 0.46, 0xc4603c)
    let a = w - 1.12
    let b = d - 1.84
    for z in [b + 0.18, b + 0.86] {
      add(V(a - 0.34, 0.43, z), V(a + 0.08, 0.47, z + 0.42), .oak, 0xc08a55)
      add(V(a - 0.34, 0.47, z), V(a - 0.30, 0.86, z + 0.42), .oak, 0xc08a55)
      for x in [a - 0.33, a + 0.04] {
        for u in [z + 0.01, z + 0.38] { add(V(x, 0, u), V(x + 0.03, 0.43, u + 0.03), .oak, 0x8a5c36) }
      }
    }
    add(V(a + 0.42, 0.81, b + 0.5), V(a + 0.7, 0.87, b + 0.78), .enamel, 0xe3ceac)
    for i in 0..<4 {
      let x = a + 0.48 + Double(i % 2) * 0.1
      let z = b + 0.55 + Double(i / 2) * 0.1
      add(V(x, 0.87, z), V(x + 0.08, 0.93, z + 0.08), .enamel, [0xd9542f, 0xe7a233, 0x8aa84b, 0xc63f2e][i])
    }
    plant(w - 0.35, -d + 0.4, 1.45)
    plant(-w + 0.38, -d + 0.38, 1.05)
    // The bedroom behind the door: a bed on the right, a rug, a plant and books on the sideboard.
    let back = -d - 0.12
    let middle = (far + 0.55 + back) / 2
    add(V(w - 2.05, 0.12, middle - 0.72), V(w - 0.04, 0.4, middle + 0.72), .oak, 0x9a6a41)
    add(V(w - 2.02, 0.4, middle - 0.68), V(w - 0.1, 0.56, middle + 0.68), .textile, 0xf0e7d8)
    add(V(w - 2.04, 0.44, middle - 0.71), V(w - 0.95, 0.59, middle + 0.71), .textile, 0x3f6b6a)
    add(V(w - 0.08, 0.12, middle - 0.76), V(w, 1.05, middle + 0.76), .oak, 0x9a6a41)
    for z in [middle - 0.6, middle + 0.06] {
      add(V(w - 0.52, 0.56, z), V(w - 0.12, 0.7, z + 0.54), .textile, 0xfaf4e8)
    }
    add(V(-1.0, 0, middle - 0.75), V(w - 1.7, 0.008, middle + 0.75), .textile, 0xd9b98a)
    for i in 0..<9 {
      let x = -w + 0.35 + Double(i) * 0.07
      add(
        V(x, 0.85, far + 0.1), V(x + 0.06, 1.1 + 0.05 * rng.sample(), far + 0.32), .enamel,
        [0xc4603c, 0xe3ceac, 0x2f5d62, 0xcba16c][i % 4])
    }
    add(V(-0.7, 0.85, far + 0.14), V(-0.42, 1.18, far + 0.4), .enamel, 0xe8dcc6)
    add(V(0.5, 1.2, far), V(1.5, 1.95, far + 0.04), .enamel, 0x343136)
    add(V(0.55, 1.25, far + 0.04), V(1.45, 1.9, far + 0.05), .art, 0xc4603c)
    boxes += more
  }

  public mutating func closeDoor() {
    guard let p = doorway, door == nil else { return }
    let width = home == Site.barn.rawValue ? 1.25 : 0.73
    let height = home == Site.barn.rawValue ? 2.65 : 2.24
    let panel = SimBox(p - V(width, 1, 0.1), p + V(width, height - 1, 0), .oak, 0x835537)
    door = panel
    boxes.append(panel)
  }

  public mutating func movePerson(to feet: SIMD3<Double>?) {
    if let person { boxes.removeAll { $0 == person } }
    person = nil
    guard let p = feet, (p * p).sum() < 10000 else { return }
    let shape = SimBox(p - V(0.23, 0, 0.16), p + V(0.23, 1.8, 0.16), .textile, 0xc7503c)
    person = shape
    boxes.append(shape)
  }

  mutating func moveVehicle(to p: V?) {
    if let vehicle { boxes.removeAll { $0 == vehicle } }
    vehicle = nil
    if let p {
      let shape = SimBox(p - V(0.4, 0, 0.3), p + V(0.4, 0.42, 0.3), .enamel, 0xff9821)
      boxes.append(shape)
      vehicle = shape
    }
  }

  public func clearance(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> Double {
    guard (p * p).sum().isFinite, (h * h).sum().isFinite, h.min() >= 0 else { return 0 }
    let gap = max(0, p.y - h.y - groundHeight(x: p.x) - abs(slope) * h.x)
    let boxed = boxes.dropFirst().reduce(gap) { min($0, $1.distance(from: p, halfExtents: h)) }
    return min(boxed, scanned?.clearance(at: p, halfExtents: h, above: Self.skirting) ?? .infinity)
  }

  /// Positive yaw turns clockwise. Positive pitch looks up.
  public static func pose(at position: SIMD3<Double>, yaw: Double, pitch: Double = 0) -> Pose {
    let s = sin(pitch / 2)
    let c = cos(pitch / 2)
    let t = sin(-yaw / 2)
    let u = cos(-yaw / 2)
    return Pose(position: position, rotation: .init(s * u, c * t, -s * t, c * u))
  }
}
