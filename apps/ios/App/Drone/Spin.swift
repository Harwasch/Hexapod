import Capture
import DroneKit
import Foundation
import LiveSplat

typealias World = SIMD3<Double>
typealias PlanPoint = SIMD2<Double>

func dot(_ a: World, _ b: World) -> Double { (a * b).sum() }
func cross(_ a: World, _ b: World) -> World {
  World(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x)
}

extension Pose {
  var sound: Bool {
    let norm = (rotation * rotation).sum()
    return (0.999...1.001).contains(norm)
      && position.indices.allSatisfy { abs(position[$0]) < 10000 }
  }

  func rotateRay(_ vector: World) -> World {
    let q = World(rotation.x, rotation.y, rotation.z)
    return vector + 2 * cross(q, cross(q, vector) + rotation.w * vector)
  }
}

extension Lens {
  var usable: Bool {
    (0.01...100).contains(fx) && (0.01...100).contains(fy)
      && (0...1).contains(cx) && (0...1).contains(cy)
  }
}

func imageSize(_ width: Int, _ height: Int) -> Bool {
  (1...4096).contains(width) && (1...4096).contains(height)
}

extension CameraFrame {
  var usable: Bool {
    imageSize(width, height) && lens.usable && luma.count == width * height
      && (rgb == nil || rgb?.count == width * height * 3)
  }
}

extension DepthView {
  var usable: Bool {
    imageSize(width, height) && metres.count == width * height && lens.usable
      && camera.sound && (0...1).contains(relativeError) && time >= 0 && time.isFinite
  }

  func ray(_ uv: PlanPoint) -> World {
    camera.rotateRay(World((uv.x - lens.cx) / lens.fx, (lens.cy - uv.y) / lens.fy, -1))
  }

  func sample(_ i: Int) -> World? {
    let d = Double(metres[i])
    guard d > 0, d <= 10 else { return nil }
    let uv =
      (PlanPoint(Double(i % width), Double(i / width)) + 0.5)
      / PlanPoint(Double(width), Double(height))
    return camera.position + ray(uv) * d
  }
}

/// A read-only consumer of the ordinary phone recorder. The capture remains in its upload queue.
/// CaptureFrame time is relative to the first AR frame. The caller supplies that frame's uptime.
struct SpinCapture {
  let origin: Double
  private(set) var frames: [SpinScan.Keyframe] = []
  private var bytes = 0
  init(origin: Double) { self.origin = origin }

  // Keep the first and latest positions while thinning a long native
  // recording. Leave space for approach and placement without raising the cap.
  mutating func thinNative() {
    guard frames.count >= 34, frames.first!.picture.width >= 1280 else { return }
    frames = frames.enumerated().compactMap { i, frame in
      i.isMultiple(of: 2) || i == frames.count - 1 ? frame : nil
    }
    bytes = frames.reduce(0) { $0 + $1.picture.luma.count + 4 * $1.depth.metres.count }
  }

  mutating func append(
    _ frame: CaptureFrame, luma: [UInt8], depth: Data? = nil, mask: Data? = nil,
    relativeError: Double = 0.02
  ) throws {
    let k = frame.intrinsics
    let w = frame.imageWidth
    let h = frame.imageHeight
    let t = frame.timestamp + origin
    let pictureOnly = frame.depth == nil
    let ref = frame.depth ?? DepthReference(file: "", confidence: "", width: 64, height: 36)
    guard frame.trackingState == "normal",
      imageSize(w, h), imageSize(ref.width, ref.height),
      pictureOnly || ref.width * h == ref.height * w,
      luma.count == w * h, k.count == 9, k.allSatisfy(\.isFinite), k[8] == 1,
      k[1] == 0, k[3] == 0, k[6] == 0, k[7] == 0, origin >= 0, t.isFinite,
      frame.timestamp >= 0, t > (frames.last?.picture.time ?? -1),
      frames.count < 120, bytes + luma.count + ref.width * ref.height * 4 <= 128 * 1024 * 1024,
      (0...1).contains(relativeError), let pose = Self.pose(frame.transform)
    else { throw CaptureError.invalidFrame }
    let lens = Lens(
      fx: k[0] / Double(w), fy: k[4] / Double(h), cx: k[2] / Double(w),
      cy: k[5] / Double(h), calibrated: true)
    guard lens.usable else { throw CaptureError.invalidFrame }
    let values: [Float]
    if pictureOnly {
      guard depth == nil, mask == nil else { throw CaptureError.invalidFrame }
      values = Array(repeating: 0, count: ref.width * ref.height)
    } else {
      guard let depth, let mask else { throw CaptureError.invalidFrame }
      var decoded = try DepthCodec.metres(
        depth, width: ref.width, height: ref.height, name: ref.file)
      let confidence = try DepthCodec.mask(
        mask, width: ref.width, height: ref.height, name: ref.confidence)
      for i in decoded.indices
      where !(1...2).contains(confidence[i]) || !(0.15...10).contains(decoded[i]) {
        decoded[i] = .nan
      }
      guard decoded.contains(where: \.isFinite) else { throw CaptureError.invalidFrame }
      values = decoded
    }
    frames.append(
      .init(
        picture: CameraFrame(time: t, width: w, height: h, luma: luma, lens: lens),
        depth: DepthView(
          time: t, width: ref.width, height: ref.height, metres: values, lens: lens,
          camera: pose, relativeError: relativeError)))
    frames[frames.count - 1].depth.pictureOnly = pictureOnly
    bytes += luma.count + values.count * 4
  }

  static func pose(_ m: [Double]) -> Pose? {
    guard m.count == 16, m.allSatisfy(\.isFinite), m[12...] == [0, 0, 0, 1] else { return nil }
    let x = World(m[0], m[4], m[8])
    let y = World(m[1], m[5], m[9])
    let z = World(m[2], m[6], m[10])
    guard [x, y, z].allSatisfy({ abs(dot($0, $0) - 1) < 0.001 }),
      abs(dot(x, y)) < 0.001, dot(cross(x, y) - z, cross(x, y) - z) < 0.000001
    else { return nil }
    // Use the largest diagonal to stay well conditioned through a half turn.
    let trace = m[0] + m[5] + m[10]
    var q = SIMD4<Double>.zero
    if trace > 0 {
      let s = 2 * sqrt(1 + trace)
      q = SIMD4((m[9] - m[6]) / s, (m[2] - m[8]) / s, (m[4] - m[1]) / s, s / 4)
    } else {
      let i = m[0] > m[5] ? (m[0] > m[10] ? 0 : 2) : (m[5] > m[10] ? 1 : 2)
      let j = (i + 1) % 3
      let k = (i + 2) % 3
      let s = 2 * sqrt(1 + 2 * m[5 * i] - trace)
      q[i] = s / 4
      q[j] = (m[4 * i + j] + m[4 * j + i]) / s
      q[k] = (m[4 * i + k] + m[4 * k + i]) / s
      q.w = (m[4 * k + j] - m[4 * j + k]) / s
    }
    let pose = Pose(position: World(m[3], m[7], m[11]), rotation: q)
    return pose.sound ? pose : nil
  }

  func prepare(mesh: ScanMesh?) throws -> SpinRoom {
    guard let centre = frames.first?.depth.camera.position else { throw CaptureError.incomplete }
    let measured = SpinPictures.measure(frames)
    let surface = try mesh ?? SpinPictures.surface(measured)
    return try SpinRoom(mesh: surface, centre: centre, frames: measured)
  }
}

/// Area-weighted Manhattan planes around the phone. A doorway into a second room must not
/// expand the boundary to the outer bounding box. No inferred plane authorises air travel.
struct SpinRoom: Sendable {
  let mesh: ScanMesh
  let frames: [SpinScan.Keyframe]
  let east: PlanPoint
  var south: PlanPoint { PlanPoint(-east.y, east.x) }
  let floor, ceiling: Double
  private(set) var limits: [Double]  // north, east, south, west, signed outwards

  init(mesh: ScanMesh, centre: World, frames: [SpinScan.Keyframe]) throws {
    guard !mesh.faces.isEmpty, mesh.faces.count <= 4_000_000, mesh.vertices.count <= 2_000_000,
      mesh.vertices.allSatisfy({ abs($0.x) < 10000 && abs($0.y) < 10000 && abs($0.z) < 10000 })
    else { throw CaptureError.invalidFile }
    self.mesh = mesh
    self.frames = frames
    func triangle(_ f: ScanMesh.Face) -> (World, World, Double)? {
      let a = World(mesh.vertices[Int(f.indices.x)])
      let b = World(mesh.vertices[Int(f.indices.y)])
      let c = World(mesh.vertices[Int(f.indices.z)])
      let n = cross(b - a, c - a)
      let area = sqrt(dot(n, n)) / 2
      guard area > 0 else { return nil }
      return ((a + b + c) / 3, n / (2 * area), area)
    }
    var votes = PlanPoint.zero
    for f in mesh.faces {
      guard f.indices.max() < mesh.vertices.count else { throw CaptureError.invalidFile }
      guard let (_, n, a) = triangle(f), abs(n.y) < 0.1 else { continue }
      let angle = 4 * atan2(n.z, n.x)
      votes += PlanPoint(cos(angle), sin(angle)) * a
    }
    let theta = atan2(votes.y, votes.x) / 4
    let axis = PlanPoint(cos(theta), sin(theta))
    east = axis
    let other = PlanPoint(-axis.y, axis.x)
    let normals =
      [-other, axis, other, -axis].map { World($0.x, 0, $0.y) } + [World(0, -1, 0), World(0, 1, 0)]
    var bins = Array(repeating: [Int: Double](), count: 6)
    for f in mesh.faces {
      guard let (p, n, a) = triangle(f) else { continue }
      for (i, v) in normals.enumerated() where abs(dot(n, v)) > 0.98 {
        if (i == 4 && f.classification == 3) || (i == 5 && f.classification == 2) { continue }
        let d = dot(p - centre, v)
        guard d >= 0.3 && d <= 50 else { continue }
        bins[i][Int((d * 20).rounded()), default: 0] += a
      }
    }
    let distances = try bins.enumerated().map { i, values -> Double in
      guard let best = values.filter({ $0.value >= 0.5 }).keys.min() else {
        throw CaptureError.incomplete
      }
      return dot(centre, normals[i]) + Double(best) / 20
    }
    floor = -distances[4]
    ceiling = distances[5]
    limits = Array(distances.prefix(4))
    guard ceiling - floor >= 1.5 else { throw CaptureError.incomplete }
  }

  /// No higher than the room, nor the 120 m allowed above the ground.
  var flightCeiling: Double { min(ceiling, floor + 120) }

  /// Closed at every doorway. Only a yes to the question in flight opens one.
  var space: ScanSpace {
    let l = limits
    let corners = [(-l[3], -l[0]), (l[1], -l[0]), (l[1], l[2]), (-l[3], l[2])]
    return ScanSpace(
      outline: corners.map { east * $0.0 + south * $0.1 }, floor: floor,
      ceiling: ceiling, throughDoorways: false)
  }

  @discardableResult mutating func drag(edge: Int, outward: Double) -> Bool {
    guard limits.indices.contains(edge), outward.isFinite,
      (0.8...100).contains(limits[edge] + limits[(edge + 2) % 4] + outward)
    else { return false }
    limits[edge] += outward
    return true
  }

  func contains(_ point: World, margin: Double) -> Bool {
    let p = PlanPoint(point.x, point.z)
    return [-south, east, south, -east].enumerated().allSatisfy {
      (p * $1).sum() + margin < limits[$0]
    }
  }

  /// Sensor-normalised tap (after undoing the view's crop and rotation). Reject walls,
  /// missing depth and foreground surfaces more than an airframe above the floor.
  func placement(uv: PlanPoint, in view: DepthView, profile: DroneProfile, yaw: Double) -> Pose? {
    guard view.usable, (0..<1).contains(uv.x), (0..<1).contains(uv.y), yaw.isFinite else {
      return nil
    }
    let i = Int(uv.y * Double(view.height)) * view.width + Int(uv.x * Double(view.width))
    let ext = profile.halfExtents
    guard let p = view.sample(i), abs(p.y - floor) <= 2 * ext.y + 0.05, view.ray(uv).y < 0,
      contains(p, margin: hypot(ext.x, ext.z))
    else { return nil }
    let pose = Pose(
      position: World(p.x, floor + ext.y, p.z), rotation: SIMD4(0, sin(yaw / 2), 0, cos(yaw / 2)))
    return pose.sound ? pose : nil
  }

  /// Suggest only one isolated compact region at airframe height. Never infer heading from
  /// a symmetric footprint. A person confirms the candidate, then tracking must lock.
  func candidate(in view: DepthView, profile: DroneProfile) -> PlanPoint? {
    guard view.usable, view.metres.count <= 500_000 else { return nil }
    let ext = profile.halfExtents
    var pixels = Set<Int>()
    for i in view.metres.indices {
      guard let p = view.sample(i), p.y > floor + ext.y, p.y < floor + ext.y * 2.5,
        contains(p, margin: hypot(ext.x, ext.z))
      else { continue }
      pixels.insert(i)
    }
    var result: PlanPoint?
    while let first = pixels.popFirst() {
      var stack = [first]
      var count = 0
      var sum = PlanPoint.zero
      var lo = PlanPoint(repeating: .infinity)
      var hi = -lo
      while let i = stack.popLast(), let p = view.sample(i) {
        let x = i % view.width
        let y = i / view.width
        for j in [i - 1, i + 1, i - view.width, i + view.width] where abs(j % view.width - x) <= 1 {
          if pixels.remove(j) != nil { stack.append(j) }
        }
        count += 1
        sum += PlanPoint(Double(x), Double(y)) + 0.5
        lo = PlanPoint(min(lo.x, p.x), min(lo.y, p.z))
        hi = PlanPoint(max(hi.x, p.x), max(hi.y, p.z))
      }
      guard count >= 6, (hi - lo).min() >= min(ext.x, ext.z),
        (hi - lo).max() <= 2.5 * hypot(ext.x, ext.z)
      else { continue }
      guard result == nil else { return nil }
      result = sum / Double(count) / PlanPoint(Double(view.width), Double(view.height))
    }
    return result
  }

  func scan(
    launch: Pose, reference: SpinScan.Keyframe? = nil, profile: DroneProfile? = nil,
    approach: [SpinScan.Keyframe] = []
  ) throws
    -> SpinScan
  {
    guard launch.sound, contains(launch.position, margin: 0),
      (floor...ceiling).contains(launch.position.y)
    else { throw CaptureError.invalidFrame }
    var registered = frames
    if let reference {
      registered = SpinPictures.registered(
        frames + approach, placement: reference, launch: launch, profile: profile)
    }
    var scan = SpinScan(
      vertices: mesh.vertices,
      triangles: mesh.faces.flatMap {
        [$0.indices.x, $0.indices.y, $0.indices.z]
      }, keyframes: registered, launch: launch)
    scan.placementDepth = reference?.depth
    if let tap = reference?.depth, tap.pictureOnly,
      profile.flatMap({ SpinPictures.outline(tap, launch: launch, profile: $0) }) == nil
    {
      scan.placementDepth?.metres = tap.metres.map { _ in .nan }
    }
    return scan
  }
}
