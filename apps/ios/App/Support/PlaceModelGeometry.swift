import Foundation
import LiveSplat

/// The triangles of a published coarse level, in the place: what the picture's camera and the
/// simulated drone need to know. Reads the plain glTF 2.0 the pipeline writes (quantized or not,
/// no compression).
enum PlaceModelGeometry {
  static let limit = 32 << 20

  struct Surface: Sendable {
    /// Three per triangle.
    var corners = [SIMD3<Float>]()
    /// As many, in the picture of that triangle. Empty unless asked for.
    var spots = [SIMD2<Float>]()
    /// One per triangle: which of `pictures`, or -1.
    var picture = [Int32]()
    /// JPEG, PNG or WebP, as they are in the file.
    var pictures = [Data]()
  }

  /// Three corners per triangle. Nil: not a file this reads.
  static func corners(_ glb: Data, pose: [Double]? = nil) -> [SIMD3<Float>]? {
    surface(glb, pose: pose, painted: false)?.corners
  }

  static func surface(_ glb: Data, pose: [Double]? = nil, painted: Bool = true) -> Surface? {
    func word(_ at: Int) -> Int? {
      guard at >= 0, at + 4 <= glb.count else { return nil }
      return (0..<4).reduce(0) { $0 | Int(glb[glb.startIndex + at + $1]) << (8 * $1) }
    }
    guard glb.count <= limit, word(0) == 0x4654_6C67, let head = word(12), word(16) == 0x4E4F_534A,
      20 + head <= glb.count, let size = word(20 + head), word(24 + head) == 0x004E_4942,
      28 + head + size <= glb.count,
      let file = try? JSONDecoder().decode(
        File.self, from: glb.subdata(in: glb.startIndex + 20..<glb.startIndex + 20 + head))
    else { return nil }
    let start = glb.startIndex + 28 + head
    let bin = [UInt8](glb[start..<start + size])

    var result = Surface()
    var sources = [Int: Int32]()
    var meshes = 0
    func picture(_ part: File.Primitive) -> (Int32, File.Move?)? {
      guard let m = part.material, let materials = file.materials, materials.indices.contains(m),
        let entry = materials[m].pbrMetallicRoughness?.baseColorTexture, let textures = file.textures,
        textures.indices.contains(entry.index), let source = textures[entry.index].image,
        let images = file.images, images.indices.contains(source) else { return nil }
      if let known = sources[source] { return (known, entry.extensions?.KHR_texture_transform) }
      guard let v = images[source].bufferView, let views = file.bufferViews, views.indices.contains(v) else { return nil }
      let from = views[v].byteOffset ?? 0, size = views[v].byteLength
      guard views[v].buffer == 0, from >= 0, size > 0, from <= bin.count, size <= bin.count - from else { return nil }
      sources[source] = Int32(result.pictures.count)
      result.pictures.append(Data(bin[from..<from + size]))
      return (Int32(result.pictures.count - 1), entry.extensions?.KHR_texture_transform)
    }
    func visit(_ id: Int, _ parent: Transform, _ depth: Int) -> Bool {
      guard depth < 32, let nodes = file.nodes, nodes.indices.contains(id) else { return false }
      let node = nodes[id]
      guard let own = Transform(node) else { return false }
      let world = parent.then(own)
      if let mesh = node.mesh {
        guard let all = file.meshes, all.indices.contains(mesh), meshes < 1000 else { return false }
        meshes += 1
        for part in all[mesh].primitives where (part.mode ?? 4) == 4 {
          guard let accessor = part.attributes["POSITION"], let points = file.points(accessor, bin) else { return false }
          let order: [Int]
          if let indices = part.indices {
            guard let read = file.values(indices, bin, components: 1) else { return false }
            order = read.map { Int($0) }
          } else { order = Array(points.indices) }
          guard order.allSatisfy({ points.indices.contains($0) }) else { return false }
          let placed = points.map(world.apply)
          let whole = order.prefix(order.count / 3 * 3)
          result.corners.append(contentsOf: whole.map { placed[$0] })
          guard painted else { continue }
          var seen: Int32 = -1
          var spots = [SIMD2<Float>]()
          if let (found, move) = picture(part), let uv = part.attributes["TEXCOORD_0"],
            let flat = file.values(uv, bin, components: 2), flat.count == 2 * points.count {
            let scale = move?.scale ?? [1, 1], shift = move?.offset ?? [0, 0]
            if scale.count == 2, shift.count == 2 {
              seen = found
              spots = points.indices.map {
                SIMD2(Float(flat[2 * $0] * scale[0] + shift[0]), Float(flat[2 * $0 + 1] * scale[1] + shift[1]))
              }
            }
          }
          result.spots.append(contentsOf: whole.map { seen < 0 ? .zero : spots[$0] })
          result.picture.append(contentsOf: repeatElement(seen, count: whole.count / 3))
        }
      }
      return (node.children ?? []).allSatisfy { visit($0, world, depth + 1) }
    }
    var root = Transform()
    if let p = pose, p.count == 7, p.allSatisfy(\.isFinite) {
      root = Transform(at: [p[0], p[1], p[2]], turn: [p[3], p[4], p[5], p[6]], scale: [1, 1, 1])
    }
    guard let scenes = file.scenes, scenes.indices.contains(file.scene ?? 0),
      (scenes[file.scene ?? 0].nodes ?? []).allSatisfy({ visit($0, root, 0) }),
      !result.corners.isEmpty, result.corners.allSatisfy({ $0.x.isFinite && $0.y.isFinite && $0.z.isFinite }) else { return nil }
    return result
  }

  struct Transform {
    var x = SIMD3<Float>(1, 0, 0), y = SIMD3<Float>(0, 1, 0), z = SIMD3<Float>(0, 0, 1), at = SIMD3<Float>()

    init() {}

    init(at t: [Double], turn q: [Double], scale s: [Double]) {
      let length = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]).squareRoot()
      let n = length > 0 ? q.map { $0 / length } : [0, 0, 0, 1]
      let (a, b, c, w) = (n[0], n[1], n[2], n[3])
      func column(_ x: Double, _ y: Double, _ z: Double, _ k: Double) -> SIMD3<Float> {
        SIMD3(Float(x * k), Float(y * k), Float(z * k))
      }
      x = column(1 - 2 * (b * b + c * c), 2 * (a * b + c * w), 2 * (a * c - b * w), s[0])
      y = column(2 * (a * b - c * w), 1 - 2 * (a * a + c * c), 2 * (b * c + a * w), s[1])
      z = column(2 * (a * c + b * w), 2 * (b * c - a * w), 1 - 2 * (a * a + b * b), s[2])
      at = column(t[0], t[1], t[2], 1)
    }

    init?(_ node: File.Node) {
      if let m = node.matrix {
        guard m.count == 16 else { return nil }
        func column(_ i: Int) -> SIMD3<Float> { SIMD3(Float(m[i]), Float(m[i + 1]), Float(m[i + 2])) }
        self.init()
        (x, y, z, at) = (column(0), column(4), column(8), column(12))
      } else {
        let t = node.translation ?? [0, 0, 0], q = node.rotation ?? [0, 0, 0, 1], s = node.scale ?? [1, 1, 1]
        guard t.count == 3, q.count == 4, s.count == 3 else { return nil }
        self.init(at: t, turn: q, scale: s)
      }
    }

    private func turned(_ v: SIMD3<Float>) -> SIMD3<Float> {
      let a = x * v.x, b = y * v.y, c = z * v.z
      return a + b + c
    }
    func apply(_ p: SIMD3<Float>) -> SIMD3<Float> { turned(p) + at }
    func then(_ child: Transform) -> Transform {
      var next = Transform()
      (next.x, next.y, next.z, next.at) = (turned(child.x), turned(child.y), turned(child.z), apply(child.at))
      return next
    }
  }

  struct File: Decodable {
    struct Scene: Decodable { let nodes: [Int]? }
    struct Node: Decodable {
      let children: [Int]?
      let mesh: Int?
      let matrix, translation, rotation, scale: [Double]?
    }
    struct Mesh: Decodable { let primitives: [Primitive] }
    struct Primitive: Decodable {
      let attributes: [String: Int]
      let indices, mode, material: Int?
    }
    struct Material: Decodable {
      struct Base: Decodable { let baseColorTexture: Entry? }
      struct Entry: Decodable {
        struct More: Decodable { let KHR_texture_transform: Move? }
        let index: Int
        let extensions: More?
      }
      let pbrMetallicRoughness: Base?
    }
    struct Move: Decodable { let scale, offset: [Double]? }
    struct Texture: Decodable {
      struct More: Decodable { let EXT_texture_webp: Source? }
      struct Source: Decodable { let source: Int? }
      let source: Int?
      let extensions: More?
      var image: Int? { extensions?.EXT_texture_webp?.source ?? source }
    }
    struct Image: Decodable { let bufferView: Int? }
    struct Accessor: Decodable {
      let bufferView, byteOffset: Int?
      let componentType, count: Int
      let normalized: Bool?
      let type: String
    }
    struct View: Decodable {
      let buffer, byteLength: Int
      let byteOffset, byteStride: Int?
    }
    let scene: Int?
    let scenes: [Scene]?
    let nodes: [Node]?
    let meshes: [Mesh]?
    let materials: [Material]?
    let textures: [Texture]?
    let images: [Image]?
    let accessors: [Accessor]?
    let bufferViews: [View]?

    func points(_ id: Int, _ bin: [UInt8]) -> [SIMD3<Float>]? {
      guard let flat = values(id, bin, components: 3) else { return nil }
      return stride(from: 0, to: flat.count, by: 3).map {
        SIMD3(Float(flat[$0]), Float(flat[$0 + 1]), Float(flat[$0 + 2]))
      }
    }

    func values(_ id: Int, _ bin: [UInt8], components: Int) -> [Double]? {
      guard let accessors, let bufferViews, accessors.indices.contains(id) else { return nil }
      let a = accessors[id]
      guard a.type == ["SCALAR", "VEC2", "VEC3"][components - 1], let v = a.bufferView,
        bufferViews.indices.contains(v), a.count > 0, a.count <= 6_000_000 else { return nil }
      let view = bufferViews[v]
      let size: Int, top: Double
      switch a.componentType {
      case 5120: (size, top) = (1, 127)
      case 5121: (size, top) = (1, 255)
      case 5122: (size, top) = (2, 32767)
      case 5123: (size, top) = (2, 65535)
      case 5125, 5126: (size, top) = (4, 1)
      default: return nil
      }
      let step = view.byteStride ?? size * components
      let from = view.byteOffset ?? 0, offset = a.byteOffset ?? 0
      guard view.buffer == 0, from >= 0, offset >= 0, view.byteLength >= 0, from <= bin.count,
        view.byteLength <= bin.count - from, (size * components...4096).contains(step),
        offset <= view.byteLength, (a.count - 1) * step + size * components <= view.byteLength - offset
      else { return nil }
      let unit = a.normalized == true ? 1 / top : 1
      var result = [Double]()
      result.reserveCapacity(a.count * components)
      for i in 0..<a.count {
        for j in 0..<components {
          let at = from + offset + i * step + j * size
          var raw: UInt32 = 0
          for k in 0..<size { raw |= UInt32(bin[at + k]) << UInt32(8 * k) }
          let value: Double
          switch a.componentType {
          case 5120: value = Double(Int8(truncatingIfNeeded: raw))
          case 5122: value = Double(Int16(truncatingIfNeeded: raw))
          case 5126: value = Double(Float(bitPattern: raw))
          default: value = Double(raw)
          }
          result.append(a.normalized == true ? max(-1, value * unit) : value)
        }
      }
      return result
    }
  }
}

extension GalleryCamera {
  struct View {
    let orbit: SplatOrbit
    /// Stray pieces nearer than the room itself are not drawn.
    let near: Float
  }

  /// The view of a finished model that fills the picture best. Stray pieces around a scan
  /// must not make the room small, and a room scanned from one side is seen from there.
  static func view(_ corners: [SIMD3<Float>], cut: Bool) -> View {
    let points = middle(corners)
    func candidate(_ turn: Int) -> (view: View, shown: Int) {
      let orbit = fit(points, yaw: 0.45 + Float(turn) * .pi / 6)
      let p = orbit.pose
      let back = SIMD3(p[2], p[6], p[10]), eye = SIMD3(p[3], p[7], p[11])
      let nearest = points.map { ((eye - $0) * back).sum() }.min() ?? 0
      let view = View(orbit: orbit, near: max(0.01, nearest * 0.98))
      return (view, covered(corners, view, cut: cut))
    }
    // The usual corner unless another is clearly better: places then look alike, and a new
    // build of the same room does not turn it around.
    let usual = candidate(0)
    var best = usual
    for turn in 1..<12 {
      let next = candidate(turn)
      if next.shown > best.shown { best = next }
    }
    return Float(best.shown) > Float(usual.shown) * 1.2 ? best.view : usual.view
  }

  /// A spread of points without the outer half percent along each axis.
  private static func middle(_ corners: [SIMD3<Float>]) -> [SIMD3<Float>] {
    let step = max(1, corners.count / 12_000)
    let points = stride(from: 0, to: corners.count, by: step).map { corners[$0] }
    let trim = points.count / 200
    guard trim > 0 else { return points }
    var low = SIMD3<Float>(), high = SIMD3<Float>()
    for axis in 0..<3 {
      let along = points.map { $0[axis] }.sorted()
      (low[axis], high[axis]) = (along[trim], along[along.count - 1 - trim])
    }
    let kept = points.filter { p in (0..<3).allSatisfy { p[$0] >= low[$0] && p[$0] <= high[$0] } }
    return kept.isEmpty ? points : kept
  }

  static let cells = 96

  /// How many cells of a small picture show the model.
  static func covered(_ corners: [SIMD3<Float>], _ view: View, cut: Bool) -> Int {
    let p = view.orbit.pose, half = Float(cells) / 2
    let right = SIMD3(p[0], p[4], p[8]), up = SIMD3(p[1], p[5], p[9]), back = SIMD3(p[2], p[6], p[10])
    let eye = SIMD3(p[3], p[7], p[11])
    var seen = [Bool](repeating: false, count: cells * cells)
    func project(_ point: SIMD3<Float>) -> SIMD2<Float>? {
      let d = point - eye, depth = -(d * back).sum()
      guard depth > view.near else { return nil }
      return SIMD2((d * right).sum(), (d * up).sum()) * (focal * half / depth) + SIMD2(half, half)
    }
    for i in stride(from: 0, to: corners.count - 2, by: 3) {
      guard let a = project(corners[i]), let b = project(corners[i + 1]), let c = project(corners[i + 2]) else { continue }
      func side(_ from: SIMD2<Float>, _ to: SIMD2<Float>, _ at: SIMD2<Float>) -> Float {
        let u = to - from, v = at - from
        return u.x * v.y - u.y * v.x
      }
      let area = side(a, b, c)
      guard cut ? area > 0 : area != 0 else { continue }
      let low = SIMD2(min(a.x, b.x, c.x), min(a.y, b.y, c.y)), high = SIMD2(max(a.x, b.x, c.x), max(a.y, b.y, c.y))
      guard high.x > 0, high.y > 0, low.x < Float(cells), low.y < Float(cells) else { continue }
      let x0 = Int(max(0, low.x)), x1 = Int(min(Float(cells) - 1, high.x))
      let y0 = Int(max(0, low.y)), y1 = Int(min(Float(cells) - 1, high.y))
      for y in y0...y1 {
        for x in x0...x1 where !seen[y * cells + x] {
          let at = SIMD2(Float(x) + 0.5, Float(y) + 0.5)
          let s = area > 0 ? Float(1) : -1
          if side(a, b, at) * s >= 0, side(b, c, at) * s >= 0, side(c, a, at) * s >= 0 { seen[y * cells + x] = true }
        }
      }
    }
    return seen.lazy.filter { $0 }.count
  }
}
