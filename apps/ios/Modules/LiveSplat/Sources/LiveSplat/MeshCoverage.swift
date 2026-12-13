import Foundation

/// Lengths in metres, angles in degrees, motion blur in recorded-image pixels.
public struct MeshCoverageRule: Sendable {
  public var voxel: Float = 0.05
  public var fullWeight: Float = 1.5
  public var range: Float = 2.5
  public var incidence: Float = 60
  public var blurLimitPixels: Float = 3
  public var centreDegrees: Float = 25
  public var ringOuterDegrees: Float = 65
  public static let ringSectors = 6
  public let requiredSectors = 3
  public var minimumBinWeight: Float = 0.5
  public var horizontalNormalY: Float = 0.95
  public var stripeWidth: Float = 3
  public var stripePeriod: Float = 10
  public var stripeAlpha: Float = 0.8
  var stripeStyle: SIMD4<Float> { SIMD4(stripeWidth, stripePeriod, stripeAlpha, 0) }
  public var capacity = 200_000
  public var retentionSeconds: Double = 5
  public init() {}

  public func key(_ p: SIMD3<Float>) -> SIMD3<Int32> {
    SIMD3(Int32(floor(p.x / voxel)), Int32(floor(p.y / voxel)), Int32(floor(p.z / voxel)))
  }

  public func weight(distance: Float, cosine: Float) -> Float {
    guard distance > 0, distance < range, cosine >= Float(cos(Double(incidence) * .pi / 180)) else { return 0 }
    return distance <= fullWeight ? 1 : (range - distance) / (range - fullWeight)
  }

  // Bit zero is mandatory. Additional ring sectors cannot replace it.
  public func opacity(filledBins: UInt8) -> Float {
    let centre = Int(filledBins & 1)
    let ring = min(requiredSectors, (filledBins >> 1).nonzeroBitCount)
    return 1 - Float(centre + ring) / Float(1 + requiredSectors)
  }

  fileprivate func bin(direction: SIMD3<Float>, normal: SIMD3<Float>) -> Int? {
    let cosine = meshDot(direction, normal)
    if cosine >= Float(cos(Double(centreDegrees) * .pi / 180)) { return 0 }
    guard cosine >= Float(cos(Double(ringOuterDegrees) * .pi / 180)) else { return nil }
    // Wall horizontal is a boundary. A lateral pass with modest height
    // variation can sample both sides of it. Near vertical normals use -Z.
    let reference: SIMD3<Float> = abs(normal.y) < horizontalNormalY
      ? SIMD3(0, 1, 0) : SIMD3(0, 0, -1)
    let tangent = meshCross(reference, normal)
    let bitangent = meshCross(normal, tangent)
    // Equal-length axes, so their common scale cancels in atan2.
    let angle = atan2(Double(meshDot(direction, bitangent)), Double(meshDot(direction, tangent)))
    let sector = Int(floor(angle * Double(Self.ringSectors) / (2 * .pi)))
    return 1 + (sector + Self.ringSectors) % Self.ringSectors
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
    public fileprivate(set) var filledBins: UInt8 = 0
    public fileprivate(set) var binWeights = [Float](repeating: 0, count: 1 + MeshCoverageRule.ringSectors)
    fileprivate var lastVisible = -Double.infinity
    fileprivate var epoch = -Double.infinity
    enum CodingKeys: String, CodingKey { case key, centre, normal, filledBins, binWeights }

    fileprivate mutating func include(
      direction: SIMD3<Float>, unit: SIMD3<Float>, distance: Float, time: Double, rule: MeshCoverageRule
    ) {
      // Anchor the frame on the first usable observation. Remeshing must
      // never rotate old bins, or award new ones to a stationary phone.
      let axis = epoch.isFinite ? normal : unit
      let cosine = min(meshDot(direction, unit), meshDot(direction, axis))
      let weight = rule.weight(distance: distance, cosine: cosine)
      guard weight > 0, let bin = rule.bin(direction: direction, normal: axis) else { return }
      normal = axis
      epoch = time
      binWeights[bin] = max(binWeights[bin], weight)
      if weight >= rule.minimumBinWeight { filledBins |= 1 << bin }
    }
  }

  public let rule: MeshCoverageRule
  private var slots: [SIMD3<Int32>] = []
  private var candidate = 0
  private(set) var fadeRevision = 0
  public private(set) var cells: [SIMD3<Int32>: Cell] = [:]
  public init(rule: MeshCoverageRule = .init()) {
    self.rule = rule
  }

  public func opacity(at point: SIMD3<Float>) -> Float {
    guard meshDot(point, point) < 1e12, let cell = cells[rule.key(point)] else { return 1 }
    return rule.opacity(filledBins: cell.filledBins)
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
      let before = cells[key]!.filledBins
      cells[key]!.include(direction: offset / distance, unit: unit, distance: distance,
        time: time, rule: rule)
      if before != cells[key]!.filledBins { fadeRevision += 1 }
    }
    return rule.opacity(filledBins: cells[key]!.filledBins)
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
