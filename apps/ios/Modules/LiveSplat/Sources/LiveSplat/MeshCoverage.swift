import Foundation

/// All lengths in metres, angles in degrees. The shutter-dependent angular
/// limit comes from Capture's motion cue, so changing that cue changes both.
public struct MeshCoverageRule: Sendable {
  public var voxel: Float = 0.05
  public var fullWeight: Float = 1.5
  public var range: Float = 2.5
  public var incidence: Float = 60
  public var views: Float = 3
  public var minimumViewSeparation: Float = 5
  public var spread: Float = 25
  public var stripeWidth: Float = 7
  public var stripeAlpha: Float = 0.85
  public var capacity = 200_000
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
  public private(set) var cells: [SIMD3<Int32>: Cell] = [:]
  public init(rule: MeshCoverageRule = .init()) {
    self.rule = rule
    maximumViewCosine = Float(cos(Double(rule.minimumViewSeparation) * .pi / 180))
  }

  /// One contribution per visible voxel per frame, even across anchor seams.
  /// Zero-credit cells are useful negative evidence in the holdout log.
  @discardableResult public mutating func observe(
    point: SIMD3<Float>, normal: SIMD3<Float>, camera: SIMD3<Float>, time: Double,
    steady: Bool, angularOK: Bool
  ) -> Float {
    guard meshDot(point, point) < 1e12, meshDot(normal, normal) > 0,
      meshDot(normal, normal).isFinite else { return 1 }
    let key = rule.key(point)
    let unit = normal / sqrt(meshDot(normal, normal))
    if cells[key] == nil {
      guard cells.count < rule.capacity else { return 1 }
      cells[key] = Cell(key: key, centre: (SIMD3<Float>(key) + 0.5) * rule.voxel, normal: unit)
    }
    if steady && angularOK && time > cells[key]!.epoch {
      let offset = camera - point
      let distance = sqrt(meshDot(offset, offset))
      let direction = offset / distance
      let weight = rule.weight(distance: distance, cosine: meshDot(direction, unit))
      if weight > 0 {
        cells[key]!.epoch = time
        cells[key]!.normal = unit
        cells[key]!.include(
          direction, weight: weight, maximumCosine: maximumViewCosine, limit: rule.directionLimit)
      }
    }
    let value = cells[key]!
    return rule.opacity(weightedViews: value.weightedViews, spreadDegrees: value.spreadDegrees)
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
