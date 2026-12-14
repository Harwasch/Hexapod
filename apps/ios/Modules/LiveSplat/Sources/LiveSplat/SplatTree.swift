import Foundation
#if canImport(CryptoKit)
  import CryptoKit
#endif

/// One atomic cache file: packed node ranges followed by the index and its length.
/// Mappings survive replacement. No decoded position array is kept for picking.
public struct SplatTree: Sendable {
  struct Node: Codable, Sendable {
    let center: SIMD3<Float>
    let radius, padding, error: Float
    let start, count: Int
    var children: [Int]
  }
  private struct Index: Codable {
    let identity: String
    let nodes: [Node]
    let total: Int
  }
  let nodes: [Node]
  let total: Int
  let reused: Bool
  let bytes: Data
  public var center: SIMD3<Float> { nodes[0].center }
  public var radius: Float { max(0.15, nodes[0].radius) }

  public static func open(data: Data, cloud: CloudSplatFrame?, cache: URL) throws -> Self {
    let encoder = JSONEncoder()
    encoder.outputFormatting = .sortedKeys
    let frame = try encoder.encode(cloud)
    #if canImport(CryptoKit)
      let hash = Data(SHA256.hash(data: data)).base64EncodedString()
    #else
      // Linux has no CryptoKit. Exercise the same full-content invalidation.
      let hash = String(data.reduce(UInt64(14695981039346656037)) { ($0 ^ UInt64($1)) &* 1099511628211 })
    #endif
    let identity = "1-\(frame.base64EncodedString())-\(hash)"
    if let old = try? load(cache, identity: identity, reused: true) { return old }
    let reader = try SplatReader(data)
    return try build(at: cache, identity: identity) { emit in
      try reader.read(cloud: cloud) { try emit(PackedSplat($0)) }
    }
  }

  private static func load(_ url: URL, identity: String, reused: Bool) throws -> Self {
    let bytes = try Data(contentsOf: url, options: .alwaysMapped)
    guard bytes.count > 8 else { throw LiveSplatError.invalidGaussian }
    let length = bytes.withUnsafeBytes {
      $0.loadUnaligned(fromByteOffset: bytes.count - 8, as: UInt64.self)
    }
    guard length <= bytes.count - 8 else { throw LiveSplatError.invalidGaussian }
    let end = bytes.count - 8 - Int(length)
    let index = try JSONDecoder().decode(Index.self, from: bytes[end..<(bytes.count - 8)])
    guard index.identity == identity, !index.nodes.isEmpty, index.total > 0,
      index.total <= UInt32.max, end % 32 == 0 else { throw LiveSplatError.invalidGaussian }
    var next = 0, leaves = 0
    for (i, node) in index.nodes.enumerated() {
      guard node.start == next, node.count > 0, node.count <= end / 32 - next,
        node.children.allSatisfy({ $0 > i && $0 < index.nodes.count })
      else { throw LiveSplatError.invalidGaussian }
      next += node.count
      if node.children.isEmpty { leaves += node.count }
    }
    guard next == end / 32, leaves == index.total else { throw LiveSplatError.invalidGaussian }
    return Self(nodes: index.nodes, total: index.total, reused: reused, bytes: bytes)
  }

  func point(at index: Int) -> PackedSplat {
    bytes.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: index * 32, as: PackedSplat.self) }
  }

  public func hit(eye: SIMD3<Float>, ray: SIMD3<Float>, cuts: [RoomSlab]) -> SIMD3<Float>? {
    var best = Float.infinity
    var result: SIMD3<Float>?
    bytes.withUnsafeBytes { raw in
      let points = raw.prefix(raw.count / 32 * 32).bindMemory(to: PackedSplat.self)
      for node in nodes where node.children.isEmpty {
        let d = node.center - eye
        let t = meshDot(d, ray)
        let r = node.radius + max(0, t + node.radius) * 0.02
        let delta = d - ray * t
        if t + node.radius <= 0 || t - node.radius >= best || meshDot(delta,delta) > r*r { continue }
        for i in node.start..<(node.start + node.count) {
          let p = points[i].position
          let v = p - eye
          let depth = meshDot(v, ray)
          guard depth > 0, depth < best else { continue }
          let off = v - ray * depth
          if meshDot(off, off) < depth * depth * 0.0004 && !cuts.contains(where: { $0.contains(p) }) {
            result = p
            best = depth
          }
        }
      }
    }
    return result
  }

  static func build(at url: URL, identity: String = "", leafSize: Int = 16_384,
    generate: ((PackedSplat) throws -> Void) throws -> Void) throws -> Self {
    let fm = FileManager.default
    let dir = url.deletingLastPathComponent().appendingPathComponent(UUID().uuidString)
    try fm.createDirectory(at: dir, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: dir) }
    let source = try Bucket(dir)
    try generate { try source.append($0) }
    try source.finish()
    guard source.count > 0 else { throw LiveSplatError.invalidGaussian }
    let temp = dir.appendingPathComponent("tree")
    let output = try writer(temp)
    var nodes = [Node]()
    var start = 0

    func buildNode(_ input: Bucket, depth: Int) throws -> Int {
      try Task.checkCancellation()
      let id = nodes.count
      let extent = input.high - input.low
      let center = input.low + extent / 2
      let radius = sqrt(meshDot(extent, extent)) / 2
      guard radius.isFinite else { throw LiveSplatError.invalidGaussian }
      let split = input.count > leafSize
      let error = split ? radius / 4 : 0  // diagonal of one 8³ grid cell
      var children = [Bucket]()
      var padding = input.padding
      var count = input.count
      do {
        let raw = try Data(contentsOf: input.url, options: .alwaysMapped)
        guard raw.count == count * 32 else { throw LiveSplatError.invalidGaussian }
        if split {
          children = try (0..<8).map { _ in try Bucket(dir) }
          var cells = Array(repeating: Cell(), count: 512)
          try raw.withUnsafeBytes { bytes in
            let points = bytes.bindMemory(to: PackedSplat.self)
            for i in points.indices {
              let point = points[i]
              let p = point.position
              let x = grid(p.x, input.low.x, extent.x)
              let y = grid(p.y, input.low.y, extent.y)
              let z = grid(p.z, input.low.z, extent.z)
              cells[x + 8*y + 64*z].include(point)
              // Stop unbounded subdivision of coincident or pathological data.
              let octant = radius == 0 || depth >= 24 ? i * 8 / count : x/4 + 2*(y/4) + 4*(z/4)
              try children[octant].append(point)
            }
          }
          for child in children { try child.finish() }
          let coarse = try cells.compactMap { try $0.merged() }
          for point in coarse { padding = max(padding, point.support) }
          try output.write(contentsOf: coarse.withUnsafeBytes { Data($0) })
          count = coarse.count
        } else {
          try output.write(contentsOf: raw)
        }
      }
      try fm.removeItem(at: input.url)
      nodes.append(Node(center: center, radius: radius, padding: padding, error: error,
        start: start, count: count, children: []))
      start += count
      for child in children where child.count > 0 {
        let childID = try buildNode(child, depth: depth + 1)
        nodes[id].children.append(childID)
      }
      return id
    }

    _ = try buildNode(source, depth: 0)
    let index = try JSONEncoder().encode(Index(identity: identity, nodes: nodes, total: source.count))
    try output.write(contentsOf: index)
    try output.write(contentsOf: withUnsafeBytes(of: UInt64(index.count)) { Data($0) })
    try output.close()
    try Task.checkCancellation()
    guard rename(temp.path, url.path) == 0 else { throw LiveSplatError.unavailable }
    return try load(url, identity: identity, reused: false)
  }
}

private func grid(_ x: Float, _ low: Float, _ size: Float) -> Int {
  size > 0 ? min(7, Int((x - low) / size * 8)) : 0
}

private func writer(_ url: URL) throws -> FileHandle {
  guard FileManager.default.createFile(atPath: url.path, contents: nil) else {
    throw LiveSplatError.unavailable
  }
  return try FileHandle(forWritingTo: url)
}

private extension PackedSplat {
  // Frobenius upper bound on the projected three-sigma support.
  var support: Float { 3 * sqrt(Float(6)) * scale }
}

/// Only eight small write buffers per split. Close and release before descending.
private final class Bucket {
  let url: URL
  let file: FileHandle
  var low = SIMD3<Float>(repeating: .infinity)
  var high = SIMD3<Float>(repeating: -.infinity)
  var padding: Float = 0
  var count = 0
  private var batch = [PackedSplat]()

  init(_ directory: URL) throws {
    url = directory.appendingPathComponent(UUID().uuidString)
    file = try writer(url)
  }

  func append(_ point: PackedSplat) throws {
    let p = point.position
    low = SIMD3(min(low.x,p.x), min(low.y,p.y), min(low.z,p.z))
    high = SIMD3(max(high.x,p.x), max(high.y,p.y), max(high.z,p.z))
    padding = max(padding, point.support)
    batch.append(point)
    count += 1
    if batch.count == 4096 {
      try Task.checkCancellation()
      try flush()
    }
  }

  func flush() throws {
    if !batch.isEmpty {
      try file.write(contentsOf: batch.withUnsafeBytes { Data($0) })
      batch.removeAll(keepingCapacity: true)
    }
  }

  func finish() throws {
    try flush()
    batch = []
    try file.close()
  }
}

/// Opacity-weighted moments, adding centre variance to the mean diagonal
/// covariance. Only internal nodes discard orientation.
private struct Cell {
  var weight = 0.0
  var mean = SIMD3<Double>.zero
  var moment = SIMD3<Double>.zero
  var color = SIMD4<Double>.zero

  mutating func include(_ p: PackedSplat) {
    let c = SIMD4<Double>(p.color)
    let w = max(1.0 / 255, c.w)
    let offset = SIMD3<Double>(p.position) - mean
    weight += w
    mean += offset * (w / weight)
    var variance = SIMD3<Double>.zero
    for i in 0..<3 {
      let row = p.row(i)
      variance[i] = Double(meshDot(row, row))
    }
    moment += (variance + offset * (SIMD3<Double>(p.position) - mean)) * w
    color += c * w
  }

  func merged() throws -> PackedSplat? {
    guard weight > 0 else { return nil }
    let s = SIMD3<Float>((moment / weight).squareRoot())
    return try PackedSplat(SavedGaussian(position: SIMD4(SIMD3<Float>(mean), 1),
      color: SIMD4<Float>(color / weight), axisX: SIMD4(s.x,0,0,0),
      axisY: SIMD4(0,s.y,0,0), axisZ: SIMD4(0,0,s.z,0)))
  }
}
