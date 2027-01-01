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
  var structural = false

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
  public static let profile = DroneProfile(
    model: "Simulated", simulated: true,
    halfExtents: .init(0.14, 0.06, 0.14), lens: lens, gimbalRange: -1.48...1.05,
    // At 3 m/s the model needs 1.05 m to react and 3.75 m to brake at 1.2 m/s².
    // Reserve residual gust (0.361), wind (0.011), oscillation and noise (<0.06) separately.
    fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32),
    flightSeconds: 720, speedCap: 3, wind: 0.45)
  public enum WallTextures: String, Sendable { case same, own }
  public var walls: WallTextures = .same
  public enum ThinObjects: String, Sendable { case dark, wall }
  public internal(set) var thin: ThinObjects = .dark
  public var residual: ResidualDraught?
  public let home: Int
  public let seed: UInt64
  public internal(set) var slope = 0.0
  public internal(set) var wind = SIMD3<Double>.zero
  public internal(set) var launch = Pose(position: .init(0, 0.06, 0), rotation: .init(0, 0, 0, 1))
  public let space: ScanSpace
  public let doorway: SIMD3<Double>?
  public internal(set) var boxes: [SimBox]
  private var door: SimBox?
  var vehicle: SimBox?
  private var person: SimBox?

  public init(home: Int = 0, seed: UInt64 = 1, thin: ThinObjects = .dark) {
    self.thin = thin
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
    // Finish the shell before placing furniture, books and artwork.
    for i in shapes.indices { shapes[i].structural = true }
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
    // Only the camouflage trial adds the 3 cm upright, just beyond
    // the spin and within a short forward leg. The yard has no ceiling.
    if thin == .wall && !yard {
      add(V(-0.415, 0, -1.115), V(-0.385, h, -1.085), .brass, 0x453e35)
    }
    boxes = shapes
    space = ScanSpace(
      outline: [.init(-w, far), .init(w, far), .init(w, d), .init(-w, d)],
      floor: 0, ceiling: h, throughDoorways: split)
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
    return boxes.dropFirst().reduce(gap) { min($0, $1.distance(from: p, halfExtents: h)) }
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
