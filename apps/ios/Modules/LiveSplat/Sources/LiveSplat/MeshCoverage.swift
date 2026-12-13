import Foundation

/// Lengths in metres, angles in degrees, motion blur in recorded-image pixels.
public struct MeshCoverageRule: Sendable {
  public var voxel: Float = 0.05
  public var fullWeight: Float = 1.5
  public var range: Float = 2.5
  public var incidence: Float = 60
  public var blurLimitPixels: Float = 3
  public var views: Float = 3
  public var minimumViewSeparation: Float = 5
  public var spread: Float = 25
  public var stripeWidth: Float = 2
  public var stripePeriod: Float = 10
  public var stripeAlpha: Float = 0.5
  var stripeStyle: SIMD4<Float> { SIMD4(stripeWidth, stripePeriod, stripeAlpha, 0) }
  public var capacity = 200_000
  public var retentionSeconds: Double = 5
  public var directionLimit = 32
  public init() {}

  public func key(_ p: SIMD3<Float>) -> SIMD3<Int32> {
    SIMD3(Int32(floor(p.x / voxel)), Int32(floor(p.y / voxel)), Int32(floor(p.z / voxel)))
  }

  public func weight(distance: Float, cosine: Float) -> Float {
    guard distance > 0, distance < range, cosine >= Float(cos(Double(incidence) * .pi / 180)) else { return 0 }
    return distance <= fullWeight ? 1 : (range - distance) / (range - fullWeight)
  }

  public func opacity(weightedViews: Float, spreadDegrees: Float) -> Float {
    1 - min(1, weightedViews / views, spreadDegrees / spread)
  }
}

func meshDot(_ a: SIMD3<Float>, _ b: SIMD3<Float>) -> Float {
  a.x*b.x + a.y*b.y + a.z*b.z
}

public struct MeshCoverage: Sendable {
  public struct Cell: Encodable, Sendable {
    public let key: SIMD3<Int32>
    public let centre: SIMD3<Float>
    public fileprivate(set) var normal: SIMD3<Float>
    public fileprivate(set) var weightedViews: Float = 0
    public fileprivate(set) var spreadDegrees: Float = 0
    fileprivate var lastVisible = -Double.infinity
    fileprivate var epoch = -Double.infinity
    fileprivate var directions: [SIMD3<Float>] = []
    enum CodingKeys: String, CodingKey { case key, centre, normal, weightedViews, spreadDegrees }

    fileprivate mutating func include(
      _ direction: SIMD3<Float>, weight: Float, maximumCosine: Float, limit: Int
    ) {
      var smallest: Float = 1
      var nearest: Float = -1
      var index = 0
      for i in directions.indices {
        let cosine = meshDot(direction, directions[i])
        // A repeat earns neither view weight nor additional spread.
        if cosine > maximumCosine { return }
        smallest = min(smallest, cosine)
        if cosine > nearest { nearest = cosine; index = i }
      }
      weightedViews += weight
      if !directions.isEmpty {
        spreadDegrees = max(spreadDegrees, atan2(
          sqrt(max(0, 1 - smallest * smallest)), smallest) * 180 / .pi)
      }
      // Keep diverse samples and the historical maximum. At saturation this
      // conservative estimate can miss a pair, never invent angular credit.
      if directions.count < limit {
        directions.append(direction)
      } else {
        directions[index] = direction
      }
    }
  }

  public let rule: MeshCoverageRule
  private let maximumViewCosine: Float
  private var slots: [SIMD3<Int32>] = []
  private var candidate = 0
  private(set) var fadeRevision = 0
  public private(set) var cells: [SIMD3<Int32>: Cell] = [:]
  public init(rule: MeshCoverageRule = .init()) {
    self.rule = rule
    maximumViewCosine = Float(cos(Double(rule.minimumViewSeparation) * .pi / 180))
  }

  public func opacity(at point: SIMD3<Float>) -> Float {
    guard meshDot(point, point) < 1e12, let cell = cells[rule.key(point)] else { return 1 }
    return rule.opacity(weightedViews: cell.weightedViews, spreadDegrees: cell.spreadDegrees)
  }

  // At saturation probe one slot per new sample. Keep work bounded and protect
  // the current sweep even if the scene is larger than the coverage log.
  private mutating func reserve(_ key: SIMD3<Int32>, time: Double) -> Bool {
    if slots.count < rule.capacity {
      slots.append(key)
      return true
    }
    guard !slots.isEmpty else { return false }
    defer { candidate = (candidate + 1) % slots.count }
    let old = slots[candidate]
    guard time - cells[old]!.lastVisible > rule.retentionSeconds else { return false }
    cells.removeValue(forKey: old)
    fadeRevision += 1
    slots[candidate] = key
    return true
  }

  /// One contribution per visible voxel per frame, even across anchor seams.
  /// Zero-credit cells are useful negative evidence in the holdout log.
  @discardableResult public mutating func observe(
    point: SIMD3<Float>, normal: SIMD3<Float>, camera: SIMD3<Float>, time: Double,
    blurPixels: Float
  ) -> Float {
    let offset = camera - point
    let distance = sqrt(meshDot(offset, offset))
    guard distance > 0, distance < rule.range, time.isFinite,
      meshDot(point, point) < 1e12, meshDot(normal, normal) > 0,
      meshDot(normal, normal).isFinite else { return opacity(at: point) }
    let key = rule.key(point)
    let unit = normal / sqrt(meshDot(normal, normal))
    if cells[key] == nil {
      guard reserve(key, time: time) else { return 1 }
      cells[key] = Cell(key: key, centre: (SIMD3<Float>(key) + 0.5) * rule.voxel, normal: unit)
    }
    cells[key]!.lastVisible = time
    if blurPixels >= 0, blurPixels < rule.blurLimitPixels, time > cells[key]!.epoch {
      let direction = offset / distance
      let weight = rule.weight(distance: distance, cosine: meshDot(direction, unit))
      if weight > 0 {
        let before = cells[key]!.weightedViews
        cells[key]!.epoch = time
        cells[key]!.normal = unit
        cells[key]!.include(
          direction, weight: weight, maximumCosine: maximumViewCosine, limit: rule.directionLimit)
        if before != cells[key]!.weightedViews { fadeRevision += 1 }
      }
    }
    let value = cells[key]!
    return rule.opacity(weightedViews: value.weightedViews, spreadDegrees: value.spreadDegrees)
  }

  /// Other batches can change a shared voxel after its vertices were packed.
  /// Copy only on a changed fade, leaving previous draw submissions immutable.
  func refreshedVertices(_ points: UnsafeBufferPointer<SIMD4<Float>>) -> [SIMD4<Float>]? {
    var updated: [SIMD4<Float>]?
    for (i, point) in points.enumerated() {
      let fade = opacity(at: SIMD3(point.x, point.y, point.z))
      if fade != point.w {
        if updated == nil { updated = Array(points) }
        updated?[i].w = fade
      }
    }
    return updated
  }

  public func write(to url: URL) throws {
    let encoder = JSONEncoder()
    var chunk = Data()
    _ = FileManager.default.createFile(atPath: url.path, contents: nil)
    let file = try FileHandle(forWritingTo: url)
    defer { try? file.close() }
    for cell in cells.values {
      chunk.append(try encoder.encode(cell))
      chunk.append(10)
      if chunk.count >= 65536 {
        try file.write(contentsOf: chunk)
        chunk.removeAll(keepingCapacity: true)
      }
    }
    try file.write(contentsOf: chunk)
  }
}
