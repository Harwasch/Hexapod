import DroneKit
import Foundation

/// Position, scan fraction, linear RGB and confidence for the Metal point renderer.
struct DronePoint: Sendable {
  var position: SIMD4<Float>
  let color: SIMD4<Float>
  /// The way the surface faces, or zero where that isn't known. Seen from outside the room, those, ceilings
  /// and the nearest walls are left out, so the inside stays in view.
  let normal: SIMD4<Float>

  init(
    _ p: World, _ rgb: World, fraction: Double = 0, sparkle: Double = 1, normal: World = .zero
  ) {
    self.normal = SIMD4(Float(normal.x), Float(normal.y), Float(normal.z), 0)
    position = SIMD4(Float(p.x), Float(p.y), Float(p.z), Float(fraction))
    color = SIMD4(Float(rgb.x), Float(rgb.y), Float(rgb.z), Float(sparkle))
  }
}

/// Fixed spatial budget. A newer depth replaces the same cell without duplicating it. What the phone
/// saw before the flight is grey until the drone has been there.
struct DroneCloud: Sendable {
  private var index = [SIMD3<Int>: Int]()
  private(set) var points = [DronePoint]()
  private var last = -Double.infinity
  /// What the phone saw, by cells of 8 cm.
  private var earlier = [SIMD3<Int>: [Int]]()
  /// A cell and the six it touches, so no grey is left between colours.
  private static let around = [
    SIMD3(0, 0, 0), SIMD3(1, 0, 0), SIMD3(-1, 0, 0), SIMD3(0, 1, 0), SIMD3(0, -1, 0),
    SIMD3(0, 0, 1), SIMD3(0, 0, -1),
  ]
  let limit: Int
  init(limit: Int = 800_000) { self.limit = limit }

  mutating func add(_ view: DepthView, frame: CameraFrame, before: Bool = false) {
    guard view.usable, view.time > last, view.time == frame.time, frame.usable,
      view.lens == frame.lens
    else { return }
    last = view.time
    let step = max(1, view.metres.count / 20_000)
    for i in stride(from: 0, to: view.metres.count, by: step) {
      guard let point = view.sample(i) else { continue }
      let key = SIMD3<Int>((point * 40).rounded(.toNearestOrEven))
      let x = (2 * (i % view.width) + 1) * frame.width / (2 * view.width)
      let y = (2 * (i / view.width) + 1) * frame.height / (2 * view.height)
      let pixel = y * frame.width + x
      let color: World
      if let rgb = frame.rgb {
        color = World(
          Double(rgb[3 * pixel]), Double(rgb[3 * pixel + 1]), Double(rgb[3 * pixel + 2]))
      } else {
        color = World(repeating: Double(frame.luma[pixel]))
      }
      var normal = Self.normal(view, i, point)
      if normal == .zero, let j = index[key] {
        let known = points[j].normal
        normal = World(Double(known.x), Double(known.y), Double(known.z))
      }
      let sample = DronePoint(point, color / 255, fraction: before ? 2 : 0, normal: normal)
      let cell = SIMD3<Int>((point * 12.5).rounded(.down))
      if !before, !earlier.isEmpty {
        for side in Self.around {
          guard let old = earlier.removeValue(forKey: cell &+ side) else { continue }
          for j in old where points[j].position.w > 1 { points[j].position.w = -1 }
        }
      }
      if let j = index[key] {
        points[j] = sample
      } else if points.count < limit {
        index[key] = points.count
        if before { earlier[cell, default: []].append(points.count) }
        points.append(sample)
      }
    }
  }
}

/// Keeps the growing cloud in one place, so a picture costs its own points and not a copy of all.
actor LiveCloud {
  private var cloud: DroneCloud
  init(_ cloud: DroneCloud) { self.cloud = cloud }
  func add(_ view: DepthView, frame: CameraFrame) -> [DronePoint] {
    cloud.add(view, frame: frame)
    return cloud.points
  }
}

extension DroneCloud {
  /// From the neighbours in the same picture, towards the camera. Across an edge in depth they belong
  /// to different things, and then it is unknown.
  private static func normal(_ view: DepthView, _ i: Int, _ point: World) -> World {
    let x = i % view.width, y = i / view.width
    let toCamera = view.camera.position - point
    func length(_ w: World) -> Double { (w * w).sum().squareRoot() }
    let reach = 0.1 * length(toCamera)
    // Either neighbour will do where the other one lies across an edge.
    func step(_ dx: Int, _ dy: Int) -> World? {
      for sign in [1, -1] {
        let a = x + sign * dx, b = y + sign * dy
        guard a >= 0, a < view.width, b >= 0, b < view.height,
          let p = view.sample(b * view.width + a)
        else { continue }
        let d = (p - point) * Double(sign)
        if length(d) < reach { return d }
      }
      return nil
    }
    guard let u = step(1, 0), let v = step(0, 1) else { return .zero }
    let n = World(v.y * u.z - v.z * u.y, v.z * u.x - v.x * u.z, v.x * u.y - v.y * u.x)
    guard length(n) > 1e-9 else { return .zero }
    let unit = n / length(n)
    return (unit * toCamera).sum() < 0 ? -1 * unit : unit
  }
}

#if DEBUG || os(iOS)
  /// Offline room in metres, also used when previewing the scan without a camera.
  enum DroneFixture {
    static func scene() -> [DronePoint] {
      var points = [DronePoint]()
      var seed = 100
      func random() -> Double {
        seed = seed * 16807 % 2_147_483_647
        return Double(seed) / 2_147_483_647
      }
      func sample(_ p: World, _ c: Int, _ shade: Double = 1) {
        let glow = exp(-0.32 * ((p.x - 1) * (p.x - 1) + (p.z + 2) * (p.z + 2)))
        var shadow = 0.0
        if p.y < 0.04 {
          shadow = 0.34 * exp(-2 * ((p.x + 0.42) * (p.x + 0.42) + p.z * p.z))
          shadow += 0.42 * exp(-4 * (p.x + 1.91) * (p.x + 1.91))
          shadow += 0.24 * exp(-5 * (p.z + 1.9) * (p.z + 1.9))
        }
        let light = shade * (0.85 + 0.12 * random() + 0.26 * glow - shadow) / 255
        let rgb = World(Double(c >> 16), Double(c >> 8 & 255), Double(c & 255)) * light
        let sparkle = random()
        let fraction = (p.x + 2.6) / 5.2 * 0.94 + random() * 0.06
        points.append(DronePoint(p, rgb, fraction: fraction, sparkle: sparkle))
      }
      func box(
        _ x: Double, _ y: Double, _ z: Double, _ w: Double, _ h: Double, _ d: Double, _ c: Int
      ) {
        let size = World(w, h, d)
        for a in 0..<3 {
          let b = (a + 1) % 3
          let k = (a + 2) % 3
          for i in stride(from: 0.0, to: size[a], by: 0.019) {
            for j in stride(from: 0.0, to: size[b], by: 0.019) {
              var p = World(x, y, z)
              p[a] += min(size[a], i + 0.019 * (0.35 + 0.3 * random()))
              p[b] += min(size[b], j + 0.019 * (0.35 + 0.3 * random()))
              sample(p, c, [0.88, 0.77, size[k] == 0 ? 1.08 : 0.68][a])
              if size[k] != 0 {
                p[k] += size[k]
                sample(p, c, [0.88, 0.77, 1.08][a])
              }
            }
          }
        }
      }
      let wood = 0xc28959
      let linen = 0xf0d8b0
      let iron = 0x302d29
      for i in 0..<26 {
        box(
          -2.6 + Double(i) * 0.2, 0, -2.2, 0.20, 0, 4.4,
          [0xc99972, 0xae805d, 0xdea57b, 0xcd9768][i % 4])
      }
      box(-2.6, 0, -2.2, 5.2, 2.8, 0, 0xeadbc3)
      box(-2.6, 0, -2.2, 0, 2.8, 4.4, 0xbdada0)
      box(-2.6, 0, -2.18, 5.2, 0.09, 0.04, linen)
      box(-2.59, 0, -2.2, 0.04, 0.09, 4.4, linen)
      box(0.2, 0.35, -2.17, 2.1, 2.21, 0, 0xbde1ef)
      for x in stride(from: 0.2, to: 2.4, by: 0.69) { box(x, 0.35, -2.15, 0.045, 2.24, 0.07, iron) }
      for y in [0.33, 1.97, 2.55] { box(0.18, y, -2.15, 2.15, 0.05, 0.07, iron) }
      box(0.11, 0.31, -2.16, 2.29, 0.08, 0.22, linen)
      for z in [-1.24, -0.36, 0.52] {
        box(-2.58, 1.29, z, 0.055, 1.05, 0.74, iron)
        box(-2.52, 1.33, z + 0.04, 0.02, 0.97, 0.66, linen)
        box(-2.49, 1.46, z + 0.14, 0.01, 0.71, 0.46, z < -0.5 ? 0xae502f : 0x415a55)
      }
      box(-1.93, 0.02, -1.51, 3.34, 0, 3.1, 0x61747a)
      for j in 0..<32 {
        box(-1.89 + Double(j) * 0.103, 0.025, -1.49, 0.019, 0, 3.06, j % 6 == 0 ? linen : 0x95a19c)
      }
      box(-2.42, 0.11, -1.48, 0.99, 0.29, 2.97, 0x975432)
      box(-2.43, 0.36, -1.48, 0.24, 0.62, 2.97, 0xb86c40)
      for j in 0..<3 {
        box(-2.21, 0.39, -1.31 + Double(j) * 0.88, 0.83, 0.18, 0.85, 0xd8894a)
        box(-2.22, 0.54, -1.31 + Double(j) * 0.88, 0.25, 0.49, 0.85, 0xc6743f)
      }
      for z in [-1.51, 1.31] { box(-2.4, 0.36, z, 1, 0.38, 0.19, 0xc97d47) }
      box(-2, 0.56, 0.81, 0.3, 0.42, 0.44, linen)
      box(-2, 0.56, -1.21, 0.26, 0.38, 0.51, 0x364e51)
      for (x, z, r, h) in [(-0.56, 0.0, 0.6, 0.42), (-0.04, 0.64, 0.32, 0.31)] {
        for i in 0..<4800 {
          let a = Double(i) * .pi * (3 - sqrt(5.0))
          let b = r * sqrt((Double(i) + 0.5) / 4800)
          sample(World(x + b * cos(a), h, z + b * sin(a)), wood, 1.2)
          sample(
            World(x + r * 0.64 * cos(a), h * Double(i % 30) / 30, z + r * 0.64 * sin(a)), 0x774322)
        }
      }
      box(-0.70, 0.43, -0.17, 0.31, 0.04, 0.4, 0x2f4144)
      box(-0.71, 0.47, -0.13, 0.26, 0.04, 0.33, linen)
      box(-2.1, 0, -2.14, 2.02, 0.7, 0.41, 0x774322)
      box(-2.12, 0.7, -2.14, 2.06, 0.05, 0.45, wood)
      for j in 0..<14 {
        box(
          -1.96 + Double(j) * 0.06, 0.76, -2, 0.05, 0.2 + random() * 0.16, 0.24,
          [linen, iron, wood][j % 3])
      }
      for j in 0..<52 { box(-2.26 + Double(j) * 0.043, 1.14, -2.16, 0.016, 1.48, 0.04, wood) }
      for (x, z, h) in [(1.84, -1.57, 1.9), (2.02, 0.91, 1.12), (-1.96, 1.64, 1.5)] {
        box(x - 0.21, 0.01, z - 0.21, 0.42, 0.43, 0.42, linen)
        for j in 0..<64 {
          let a = random() * 6.28
          let r = 0.18 + 0.34 * random()
          let top = 0.7 + (h - 0.7) * random()
          for _ in 0..<120 {
            let u = random()
            let b = r * u
            let side = sin(Double.pi * u) * 0.086 * (random() * 2 - 1)
            sample(
              World(
                x + b * cos(a) - side * sin(a), top * u + 0.32 * sin(u * Double.pi),
                z + b * sin(a) + side * cos(a)),
              [0x647d42, 0xa3b45b, 0x364f35][j % 3])
          }
        }
      }
      let cut = points.count
      box(-2.6, 0, 2.2, 5.2, 2.8, 0, 0xcabfae)
      box(2.6, 0, -2.2, 0, 2.8, 4.4, 0xb9b3a9)
      box(-2.6, 2.8, -2.2, 5.2, 0, 4.4, linen)
      box(1.18, 0, 2.14, 1.14, 2.38, 0.045, wood)
      box(1.3, 1.06, 2.09, 0.18, 0.034, 0.075, iron)
      for j in 0..<5 {
        box(2.5, 0.4, -1.04 + Double(j) * 0.43, 0.05, 2, 0.32, j % 2 == 1 ? wood : 0x774322)
      }
      for i in cut..<points.count { points[i].position.w = -1 }
      return points
    }
  }
#endif
