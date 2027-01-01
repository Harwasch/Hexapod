import DroneKit
import Foundation

extension SimulatedWorld {
  public enum Site: Int, CaseIterable, Sendable {
    case factory = 8
    case property, barn, courtyard
  }

  public init(site: Site, seed: UInt64 = 1) {
    home = site.rawValue
    self.seed = seed
    var rng = Noise(state: seed)
    var objects: [SimBox] = []
    func add(_ a: V, _ b: V, _ f: SimBox.Finish, _ color: Int) {
      objects.append(SimBox(a, b, f, color))
    }
    let w: Double
    let d: Double
    let h: Double
    let steel = 0x344c51
    let zinc = 0xb4c7bf
    let rust = 0xb65035
    var opening: V?
    switch site {
    case .factory: (w, d, h) = (55, 33, 6)
    case .property: (w, d, h) = (45, 4046.8564224 / 90, 12)
    case .barn: (w, d, h) = (4, 6, 5)
    case .courtyard: (w, d, h) = (3.8, 3.2, 5)
    }
    let gradient = site == .property ? 0.032 : 0
    slope = gradient
    wind = site == .factory ? .zero : V(0.6 + rng.sample() * 0.25, 0, 0.25)
    // Box zero is the floor's bounding slab. Ray casting and collision
    // use its actual inclined upper face.
    add(
      V(-w, -w * gradient - 0.15, -d), V(w, 0, d), site == .factory ? .stone : .turf,
      site == .factory ? 0x88908d : 0x8f9f63)
    if site == .factory || site == .courtyard {
      let top = site == .factory ? h : 2.25
      for sign in [-1.0, 1.0] {
        let x = sign * w
        let z = sign * d
        add(V(x - 0.08, 0, -d), V(x + 0.08, top, d), .plaster, 0xe4dbc5)
        add(V(-w, 0, z - 0.08), V(w, top, z + 0.08), .stone, 0xc7b6a3)
      }
    }
    for i in objects.indices { objects[i].structural = true }
    func barn(_ x: Double, _ z: Double, _ width: Double, _ depth: Double, _ colour: Int) {
      let first = objects.count
      let y = x * gradient
      let a = x - width / 2
      let b = x + width / 2
      let top = y + 3.35
      for u in [a, b] {
        add(V(u - 0.09, y - 0.4, z - depth), V(u + 0.09, top, z), .oak, colour)
      }
      add(V(a, y - 0.4, z - depth), V(b, top, z - depth + 0.16), .oak, colour)
      add(V(a, y - 0.4, z - 0.12), V(x - 1.25, top, z), .oak, colour)
      add(V(x + 1.25, y - 0.4, z - 0.12), V(b, top, z), .oak, colour)
      add(V(x - 1.25, y + 2.65, z - 0.12), V(x + 1.25, top, z), .oak, colour)
      add(V(a - 0.18, top, z - depth - 0.18), V(b + 0.18, top + 0.2, z + 0.18), .enamel, steel)
      for i in first..<objects.count { objects[i].structural = true }
      add(V(a + 0.2, y, z - depth + 0.23), V(a + 1.2, y + 0.82, z - depth + 1.1), .oak, 0xc88a46)
    }
    switch site {
    case .factory:
      add(V(-w, h, -d), V(w, h + 0.2, d), .enamel, 0xdaded9)
      objects[objects.count - 1].structural = true
      for x in stride(from: -50.0, through: 50, by: 10) {
        add(V(x - 0.12, 5.3, -d), V(x + 0.12, h, d), .enamel, steel)
        for z in [-22.0, -9, 9, 22] {
          add(V(x - 0.2, 0, z - 0.2), V(x + 0.2, h, z + 0.2), .enamel, steel)
          add(V(x - 0.23, 0, z - 0.23), V(x + 0.23, 1, z + 0.23), .enamel, 0xffb14b)
          let top = 1.4 + 0.3 * rng.sample()
          add(V(x + 1, 0, z - 1.1), V(x + 5, top, z + 1.1), .enamel, z > 0 ? rust : 0x388281)
          add(V(x + 1, top, z - 1), V(x + 4, top + 0.48, z + 1), .stone, zinc)
        }
        add(V(x + 2, 5.8, -29), V(x + 2.6, h, 29), .light, 0xfff1c6)
      }
    case .property:
      barn(-24, -8, 13, 18, rust)
      barn(22, 30, 12, 16, 0x477376)
      add(V(12, 0, -26), V(27, 4.5, -14), .plaster, 0xf9e1b1)
      add(V(11.5, 4.5, -26.5), V(27.5, 5, -13.5), .stone, steel)
      for i in objects.indices.suffix(2) { objects[i].structural = true }
      for x in [-40.0, 40] {
        add(V(x - 0.12, x * gradient, 39), V(x + 0.12, 7, 39.25), .oak, steel)
      }
      add(V(-40, 6.5, 39.12), V(40, 6.507, 39.127), .wire, steel)
      for x in stride(from: -43.0, through: 42, by: 5) {
        let y = x * gradient
        add(V(x, y, -42), V(x + 0.13, y + 1.3, -41.8), .oak, 0x684b35)
        add(V(x, y + 0.83, -42), V(x + 5, y + 1, -41.84), .oak, 0xa67b55)
      }
      for j in 0..<12 {
        let x = -34 + rng.sample() * 4
        let z = Double(j) * 4 - 14
        let y = x * gradient
        add(V(x - 0.25, y, z - 0.25), V(x + 0.25, y + 4, z + 0.25), .oak, 0x60452c)
        add(V(x - 1.7, y + 2, z - 1.6), V(x + 1.7, y + 5 + rng.sample(), z + 1.6), .turf, 0x3f6b48)
      }
    case .barn:
      barn(0, -1.6, 5.4, 4, rust)
      opening = V(0, 1, -1.6)
    case .courtyard:
      for x in [-3.1, 3.1] {
        add(V(x - 0.4, 0, -2.7), V(x + 0.4, 0.42, 2.7), .stone, 0xb46745)
        for z in [-2.0, -0.5, 1, 2] {
          add(
            V(x - 0.29, 0.42, z - 0.35), V(x + 0.29, 0.84 + rng.sample() * 0.2, z + 0.35), .turf,
            0x416c52)
        }
      }
    }
    boxes = objects
    doorway = opening
    space = ScanSpace(
      outline: [.init(-w, -d), .init(w, -d), .init(w, d), .init(-w, d)],
      floor: -gradient * w, ceiling: h, throughDoorways: true)
  }

  public func groundHeight(x: Double) -> Double { slope * x }

  public func launching(at spot: SIMD2<Double>) throws -> Self {
    let p = V(spot.x, groundHeight(x: spot.x) + 0.06, spot.y)
    guard abs(spot.x) < space.outline[2].x, spot.y > space.outline[0].y,
      spot.y < space.outline[2].y,
      !boxes.dropFirst().contains(where: {
        $0.intersects(from: p, to: p + V(0, 1.5, 0), halfExtents: V(repeating: 0.5))
      })
    else { throw DroneFailure.refused("Launch") }
    var w = self
    w.launch.position = p
    return w
  }
}
