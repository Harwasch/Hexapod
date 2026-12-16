import Foundation

// Match Metal packed_float3, float, char4 without SIMD3 padding. The
// signed bytes store a unit world vector and a separate closer flag.
struct ScanVertex: Equatable {
  let x, y, z: Float
  var fade: Float
  var hint: SIMD4<Int8>
  var position: SIMD3<Float> { SIMD3(x, y, z) }

  init(_ point: SIMD3<Float>, fade: Float, hint: MeshHint = .diagonal,
    previous: Self? = nil, blend: Float = 1, rule: MeshCoverageRule = .init())
  {
    (x, y, z) = (point.x, point.y, point.z)
    self.fade = fade
    self.hint = .zero
    guard fade > 0 else { return }
    if hint == .closer { self.hint.w = 1 }
    guard var direction = hint.direction, meshDot(direction, direction).isFinite else { return }
    if let previous, previous.hint.w == 0, previous.hint != .zero,
      meshDot(point, point) < 1e12, meshDot(previous.position, previous.position) < 1e12,
      rule.key(previous.position) == rule.key(point)
    {
      let old = SIMD4<Float>(previous.hint).xyz3
      let unit = old / sqrt(meshDot(old, old))
      direction = hint.smoothed(from: .move(unit), blend: blend).direction ?? direction
    }
    let scale = 127 / max(1, sqrt(meshDot(direction, direction)))
    self.hint = SIMD4<Int8>((SIMD4(direction, 0) * scale).rounded(.toNearestOrAwayFromZero))
  }
}

/// Local binary PLY, ARKit world metres. Preserve the per-face ARMeshClassification
/// byte even for classes that are not room boundaries.
public struct ScanMesh: Equatable, Sendable {
  public struct Face: Equatable, Sendable {
    public let indices: SIMD3<UInt32>
    public let classification: UInt8
    public init(_ indices: SIMD3<UInt32>, classification: UInt8) {
      self.indices = indices
      self.classification = classification
    }
  }
  public var vertices: [SIMD3<Float>]
  public var faces: [Face]
  public init(vertices: [SIMD3<Float>] = [], faces: [Face] = []) {
    self.vertices = vertices
    self.faces = faces
  }
  func packedVertices(opacity: [Float], hints: [MeshHint] = [],
    previous: UnsafeBufferPointer<ScanVertex>? = nil, blend: Float = 1,
    rule: MeshCoverageRule = .init()) -> [ScanVertex]?
  {
    guard opacity.count == vertices.count, hints.isEmpty || hints.count == vertices.count else { return nil }
    return vertices.indices.map { i in
      let old = i < (previous?.count ?? 0) ? previous?[i] : nil
      return ScanVertex(vertices[i], fade: opacity[i], hint: hints.isEmpty ? .diagonal : hints[i],
        previous: old, blend: blend, rule: rule)
    }
  }

  public mutating func append(_ mesh: ScanMesh) {
    let offset = UInt32(vertices.count)
    vertices.append(contentsOf: mesh.vertices)
    for face in mesh.faces {
      faces.append(Face(face.indices &+ offset, classification: face.classification))
    }
  }
  private static func header(_ n: Int, _ f: Int) -> Data {
    Data("""
    ply
    format binary_little_endian 1.0
    element vertex \(n)
    property float x
    property float y
    property float z
    element face \(f)
    property list uchar uint vertex_indices
    property uchar classification
    end_header

    """.utf8)
  }
  public func encoded() -> Data {
    var data = Self.header(vertices.count, faces.count)
    data.reserveCapacity(data.count + vertices.count * 12 + faces.count * 14)
    func word(_ value: UInt32) {
      withUnsafeBytes(of: value.littleEndian) { data.append(contentsOf: $0) }
    }
    for p in vertices { word(p.x.bitPattern); word(p.y.bitPattern); word(p.z.bitPattern) }
    for f in faces {
      data.append(3)
      word(f.indices.x); word(f.indices.y); word(f.indices.z)
      data.append(f.classification)
    }
    return data
  }
  public init(data: Data) throws {
    guard let headerEnd = data.prefix(512).range(of: Data("end_header\n".utf8))?.upperBound,
      let text = String(data: data[..<headerEnd], encoding: .utf8) else {
      throw LiveSplatError.invalidFrame
    }
    let lines = text.split(separator: "\n")
    guard lines.count == 10, let n = Int(lines[2].dropFirst("element vertex ".count)),
      let f = Int(lines[6].dropFirst("element face ".count)),
      (1...2_000_000).contains(n), (1...4_000_000).contains(f),
      data[..<headerEnd] == Self.header(n, f),
      data.count == headerEnd + n*12 + f*14 else { throw LiveSplatError.invalidFrame }
    self.init()
    vertices.reserveCapacity(n)
    faces.reserveCapacity(f)
    try data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
      var cursor = headerEnd
      func word() -> UInt32 {
        defer { cursor += 4 }
        return UInt32(littleEndian: raw.loadUnaligned(fromByteOffset: cursor, as: UInt32.self))
      }
      for _ in 0..<n {
        let p = SIMD3(Float(bitPattern: word()), Float(bitPattern: word()), Float(bitPattern: word()))
        guard meshDot(p,p) < 1e12 else { throw LiveSplatError.invalidFrame }
        vertices.append(p)
      }
      for _ in 0..<f {
        guard raw[cursor] == 3 else { throw LiveSplatError.invalidFrame }
        cursor += 1
        let indices = SIMD3(word(), word(), word())
        guard indices.max() < UInt32(n) else { throw LiveSplatError.invalidFrame }
        faces.append(Face(indices, classification: raw[cursor]))
        cursor += 1
      }
    }
  }
}
