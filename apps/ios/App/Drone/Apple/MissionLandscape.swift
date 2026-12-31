#if os(iOS) && canImport(SwiftUI)
  import Foundation

  // A deterministic, unconnected set of returns for the mission view. One stage unit
  // corresponds to 18 m on the property, 110/5.2 m in the factory and 1 m at home.
  enum MissionPlace: String, CaseIterable {
    case property, factory, room

    var units: Double { self == .property ? 18 : self == .factory ? 110 / 5.2 : 1 }
    var depth: Double { self == .property ? 2.44 : self == .factory ? 1.56 : 2.2 }
    var slope: Double { self == .property ? -0.105 : 0 }
    var returns: [DronePoint] {
      switch self {
      case .property: Self.pasture
      case .factory: Self.floor
      case .room: Self.livingRoom
      }
    }
    private static let pasture = LandscapeBuilder().make(.property)
    private static let floor = LandscapeBuilder().make(.factory)
    private static let livingRoom = DroneFixture.scene()
  }

  private final class LandscapeBuilder {
    private var points = [DronePoint]()
    private var seed = 89
    private var slope = 0.0
    private let linen = 0xf6e9cc, charcoal = 0x393d40, steel = 0x798987, oak = 0x8f6544

    func make(_ place: MissionPlace) -> [DronePoint] {
      slope = place.slope
      if place == .property { property() } else { factory() }
      return points
    }
    func random() -> Double {
      seed = seed * 16807 % 2_147_483_647
      return Double(seed) / 2_147_483_647
    }
    func dot(_ x: Double, _ y: Double, _ z: Double, _ color: Int, _ light: Double) {
      let rgb =
        World(Double(color >> 16), Double((color >> 8) & 255), Double(color & 255)) * light / 255
      let sparkle = random()
      let fraction = max(0, 0.94 * (x + 2.6) / 5.2 + 0.06 * random())
      points.append(
        DronePoint(World(x, y + z * slope, z), rgb, fraction: fraction, sparkle: sparkle))
    }
    func box(
      _ x: Double, _ y: Double, _ z: Double, _ w: Double, _ h: Double, _ d: Double, _ color: Int
    ) {
      let size = World(w, h, d)
      for a in 0..<3 {
        let b = (a + 1) % 3
        let k = (b + 1) % 3
        for i in stride(from: 0.0, to: size[a], by: 0.017) {
          for j in stride(from: 0.0, to: size[b], by: 0.017) {
            var p = World(x, y, z)
            p[a] += min(size[a], i + 0.0085)
            p[b] += min(size[b], j + 0.0085)
            let brightness = [0.86, 0.68, 1.06][a]
            dot(p.x, p.y, p.z, color, brightness * (0.96 + 0.08 * random()))
            if size[k] > 0 {
              p[k] += size[k]
              dot(p.x, p.y, p.z, color, brightness * (0.96 + 0.08 * random()))
            }
          }
        }
      }
    }

    private typealias Building = (Double, Double, Double, Double, Double, Int, Int)
    func property() {
      let trees: [(Double, Double, Double)] = [
        (-2.2, -1.95, 0.35), (-1.72, -1.9, 0.26), (-1.3, -2.12, 0.28), (-0.46, -1.96, 0.36),
        (0.17, -2.06, 0.25), (1.85, -1.97, 0.29), (2.2, -1.55, 0.23),
        (-2.16, -0.61, 0.27), (-1.8, -0.25, 0.22), (-2.18, 0.35, 0.33),
        (0.12, -0.47, 0.27), (0.46, -0.32, 0.19), (1.69, -0.18, 0.26),
        (-1.88, 1.45, 0.31), (-1.45, 1.82, 0.28), (-0.75, 1.62, 0.23),
        (0.68, 1.73, 0.29), (1.16, 1.55, 0.24), (1.55, 1.76, 0.29), (1.98, 1.34, 0.22),
      ]
      let buildings: [Building] = [
        (-1.12, 0.66, 1.05, 0.69, 0.34, linen, 0x51616a),
        (1.18, -1.23, 1.24, 0.78, 0.46, 0xbc5139, 0x443e3c),
        (-1.22, -1.05, 0.99, 0.59, 0.39, 0xb04e32, 0x68574a),
      ]
      for i in 0..<325 {
        for j in 0..<305 {
          let x = -2.6 + Double(i) * 0.016
          let z = -2.44 + Double(j) * 0.016
          let road = 0.22 + 0.26 * sin(z * 2.4)
          let drive =
            abs(x - road) < 0.126 && z > -0.61 || abs(z + 0.6) < 0.12 && x > -1.32 && x < 1.34
            || abs(z - 1.14) < 0.11 && x > -1.24 && x < 0.4
          var sun = 1 + 0.075 * sin(x * 4 + z) + 0.045 * cos(z * 8) + 0.14 * (random() - 0.5)
          for (tx, tz, r) in trees {
            let dx = x - tx - 0.18
            let dz = z - tz - 0.11
            if dx * dx + dz * dz < r * r * 1.3 { sun *= 0.62 }
          }
          for (bx, bz, w, d, _, _, _) in buildings
          where abs(x - bx - 0.1) < w * 0.62 && abs(z - bz - 0.05) < d * 0.63 { sun *= 0.71 }
          let grass = Int(floor((x + 0.23 * z) * 5)) % 2 != 0 ? 0x84905a : 0x929958
          dot(x, 0, z, drive ? 0xe2ca9d : grass, sun)
        }
      }
      box(-2.61, -0.228, -2.45, 5.22, 0.205, 4.89, 0x785539)
      for (i, tree) in trees.enumerated() {
        let (x, z, r) = tree
        box(x - 0.026, 0, z - 0.026, 0.052, r * 1.9, 0.052, oak)
        for j in 0..<5 {
          let a = Double(j) * 2.4
          let c = [0x647f39, 0x53723d, 0x8e9b39, 0x375d43, 0xb9a33d][i % 5]
          crown(
            x + cos(a) * 0.44 * r, r * (1.65 + 0.14 * Double(j)), z + sin(a) * 0.44 * r, r * 0.65, c
          )
        }
      }
      for building in buildings { house(building) }
      for z in [-2.32, 2.28] {
        for x in stride(from: -2.42, to: 2.55, by: 0.3) { box(x, 0, z, 0.029, 0.122, 0.024, oak) }
        for y in [0.055, 0.106] { box(-2.43, y, z, 4.9, 0.015, 0.021, linen) }
      }
      for x in [-2.18, -0.63, 0.91, 2.18] {
        box(x, 0, 2.06, 0.031, 0.54, 0.031, oak)
        box(x - 0.035, 0.5, 1.965, 0.105, 0.031, 0.2, charcoal)
      }
      for x in stride(from: -2.18, to: 2.18, by: 0.009) {
        for z in [1.989, 2.14] {
          dot(x, 0.518 - 0.062 * abs(sin((x + 2.18) * Double.pi / 1.54)), z, 0x262320, 1)
        }
      }
    }
    func crown(_ x: Double, _ y: Double, _ z: Double, _ r: Double, _ c: Int) {
      for _ in 0..<Int(ceil(r * r * 42000)) {
        let a = random() * 6.283
        let b = 2 * random() - 1
        let size = (0.86 + 0.19 * random()) * r
        let q = size * sqrt(1 - b * b)
        let light = 0.8 + 0.27 * b - 0.18 * cos(a) + 0.14 * random()
        dot(x + q * cos(a), y + size * b * 1.18, z + q * sin(a), c, light)
      }
    }
    private func house(_ building: Building) {
      let (x, z, w, d, h, wall, roof) = building
      let left = x - w / 2
      let front = z + d / 2
      box(left, 0, z - d / 2, w, h, d, wall)
      for u in stride(from: 0.0, to: w, by: 0.063) {
        box(left + u, 0.03, front, 0.009, h - 0.04, 0.007, wall == linen ? 0xcac2ad : 0x853629)
      }
      for u in [-0.5, 0.48] { box(x + u * w, 0, front, 0.027, h, 0.019, linen) }
      let dw = wall == linen ? 0.16 : 0.38
      box(x - dw / 2, 0, front + 0.011, dw, h * 0.83, 0.03, linen)
      box(
        x - dw / 2 + 0.022, 0, front + 0.04, dw - 0.044, h * 0.77, 0.006,
        wall == linen ? 0x453829 : 0x702f24)
      for side in [-1.0, 1.0] {
        for f in [0.28, 0.39] {
          box(x + side * w * f - 0.045, h * 0.38, front + 0.017, 0.09, 0.137, 0.014, linen)
          box(x + side * w * f - 0.034, h * 0.41, front + 0.031, 0.068, 0.11, 0.01, 0x344c53)
        }
        for u in stride(from: 0.0, to: d / 2 + 0.046, by: 0.014) {
          let rise = (d / 2 - u) * 0.63
          if rise > 0 {
            for end in [left, left + w] { box(end, h, z + side * u, 0.01, rise, 0.013, wall) }
          }
          box(
            left - 0.055, h + rise, z + side * u, w + 0.11, 0.022, 0.014, side == 1 ? roof : steel)
        }
      }
      box(left - 0.06, h + d * 0.315, z - 0.02, w + 0.12, 0.034, 0.04, steel)
      if wall == linen {
        box(x - 0.38, 0.02, front + 0.064, 0.76, 0.035, 0.16, oak)
        box(x + 0.29, h + 0.06, z - 0.14, 0.095, 0.28, 0.11, 0x9b6849)
        box(x + 0.27, h + 0.34, z - 0.16, 0.135, 0.04, 0.15, linen)
      } else {
        box(x - 0.075, h + d * 0.315, z - 0.075, 0.15, 0.11, 0.15, linen)
        box(x - 0.09, h + d * 0.315 + 0.11, z - 0.09, 0.18, 0.035, 0.18, charcoal)
      }
    }
    func factory() {
      let yellow = 0xffc34d
      let navy = 0x395773
      for i in 0..<13 {
        for j in 0..<8 {
          let color = [0x929892, 0x969b96, 0x9fa39a][(i + j) % 3]
          box(-2.6 + Double(i) * 0.4, 0, -1.56 + Double(j) * 0.39, 0.399, 0, 0.389, color)
        }
      }
      box(-2.6, -0.09, -1.56, 5.2, 0.08, 3.12, 0x494e4e)
      box(-2.6, 0, -1.56, 5.2, 0.62, 0.045, 0xbac3bc)
      box(-2.6, 0, -1.56, 0.035, 0.62, 3.12, steel)
      for i in 0..<10 {
        let x = Double(i) * 0.51 - 2.55
        box(x, 0.31, -1.509, 0.45, 0.255, 0.015, 0xcde5e5)
        box(x + 0.21, 0.31, -1.49, 0.023, 0.255, 0.015, steel)
        box(x, 0, -1.48, 0.055, 0.65, 0.08, navy)
      }
      for z in [-0.19, 0.29] { box(-2.54, 0.011, z, 5.07, 0, 0.032, yellow) }
      for x in [-0.44, 0.17] { box(x, 0.012, -1.52, 0.034, 0, 3.06, yellow) }
      for i in 0..<7 { box(-0.42, 0.014, -0.17 + Double(i) * 0.062, 0.56, 0, 0.032, linen) }
      for x in [-2.37, -1.7, -1.03] {
        for z in [-1.34, -0.94, -0.54] {
          for y in [0.065, 0.245, 0.425] {
            box(x, y, z, 0.42, 0.035, 0.31, 0xe18a36)
            for u in [0.0, 0.2] {
              if random() < 0.1 { continue }
              box(
                x + u + 0.03, y + 0.033, z + 0.02, 0.157, 0.138, 0.26,
                random() < 0.75 ? 0xc49965 : 0x5d8c98)
              box(x + u + 0.095, y + 0.17, z + 0.02, 0.025, 0.006, 0.26, linen)
            }
          }
          for u in [0.0, 0.397] {
            for v in [0.0, 0.29] { box(x + u, 0, z + v, 0.023, 0.65, 0.023, navy) }
          }
        }
      }
      for z in [-1.31, -0.78, 0.52, 1.01] {
        box(0.43, 0.04, z, 1.94, 0.115, 0.32, charcoal)
        for j in 0..<35 {
          box(0.45 + Double(j) * 0.054, 0.155, z + 0.016, 0.033, 0.022, 0.29, steel)
        }
        for x in [0.48, 1.33, 2.03] {
          box(x, 0.15, z, 0.25, 0.19, 0.32, 0x35797f)
          box(x + 0.022, 0.34, z + 0.04, 0.22, 0.058, 0.24, linen)
          box(x + 0.043, 0.22, z + 0.32, 0.164, 0.064, 0.014, charcoal)
        }
      }
      for x in [-2.33, -1.62, -0.96] {
        for z in [0.5, 1.0] {
          box(x, 0, z, 0.42, 0.055, 0.32, oak)
          box(x + 0.024, 0.055, z + 0.02, 0.37, 0.19, 0.28, 0xb58050)
          box(x + 0.19, 0.245, z + 0.02, 0.024, 0.01, 0.28, linen)
        }
      }
      for x in [-2.53, 0.32, 2.46] {
        for z in [-1.4, 1.41] { box(x, 0, z, 0.064, 0.73, 0.07, navy) }
        box(x, 0.686, -1.42, 0.07, 0.062, 2.93, 0x687781)
      }
      for z in [-0.38, -0.29] { box(-2.5, 0.74, z, 4.98, 0.062, 0.058, yellow) }
      box(1, 0.66, -0.44, 0.26, 0.158, 0.25, 0xbe632e)
    }
  }
#endif
