import Foundation

/// High-resolution shutter admission and the private JPEG evidence log only.
/// Live colour never depends on how many stills were saved.
public struct MeshCoverageRule: Sendable {
  public var stillDetail: Float
  public static func model(detail: Float = 0.001) -> Self {
    Self(stillDetail: detail)
  }
  public var voxel: Float = 0.05
  public var incidence: Float = 60
  public var blurLimitPixels: Float = 2
  public var centreDegrees: Float = 25
  public var ringOuterDegrees: Float = 65
  public static let ringSectors = 6
  public var horizontalNormalY: Float = 0.95
  public var capacity = 200_000
  public var retentionSeconds: Double = 5
  public func key(_ p: SIMD3<Float>) -> SIMD3<Int32> {
    let scaled = p * (1 / voxel)
    return SIMD3(Int32(floor(scaled.x)), Int32(floor(scaled.y)), Int32(floor(scaled.z)))
  }

  fileprivate func bin(direction: SIMD3<Float>, normal: SIMD3<Float>) -> Int? {
    let cosine = meshDot(direction, normal)
    if cosine >= Float(cos(Double(centreDegrees) * .pi / 180)) { return 0 }
    guard cosine >= Float(cos(Double(ringOuterDegrees) * .pi / 180)) else { return nil }
    let tangent = tangent(to: normal)
    let bitangent = meshCross(normal, tangent)
    // Equal-length axes, so their common scale cancels in atan2.
    let angle = atan2(Double(meshDot(direction, bitangent)), Double(meshDot(direction, tangent)))
    let sector = Int(floor(angle * Double(Self.ringSectors) / (2 * .pi)))
    return 1 + (sector + Self.ringSectors) % Self.ringSectors
  }

  private func tangent(to normal: SIMD3<Float>) -> SIMD3<Float> {
    // Wall horizontal is a boundary. A lateral pass with modest height
    // variation can sample both sides of it. Near vertical normals use -Z.
    let reference: SIMD3<Float> = abs(normal.y) < horizontalNormalY
      ? SIMD3(0, 1, 0) : SIMD3(0, 0, -1)
    return meshCross(reference, normal)
  }
}

func meshDot(_ a: SIMD3<Float>, _ b: SIMD3<Float>) -> Float {
  a.x*b.x + a.y*b.y + a.z*b.z
}

public struct MeshCoverage: Sendable {
  public struct Cell: Encodable, Sendable {
    public fileprivate(set) var key: SIMD3<Int32>
    public fileprivate(set) var centre: SIMD3<Float>
    fileprivate var owner: UUID?
    fileprivate var point = SIMD3<Float>.zero
    public fileprivate(set) var normal: SIMD3<Float>
    public fileprivate(set) var filledBins: UInt8 = 0
    public fileprivate(set) var binWeights = [Float](repeating: 0, count: 1 + MeshCoverageRule.ringSectors)
    public fileprivate(set) var stillCount = 0
    public fileprivate(set) var separated = false
    // Until one pair qualifies, even rays in the same angular bin may be 15° apart.
    fileprivate var rays: [SIMD3<Float>] = []
    fileprivate var stillOpacity: Float {
      if stillCount == 0 { return 1 }
      return stillCount >= 3 && separated && filledBins & 1 != 0 ? 0 : 0.5
    }

    fileprivate mutating func addStill(ray: SIMD3<Float>, bin: Int, time: Double) {
      if !separated {
        separated = rays.contains { meshDot($0, ray) <= cos(Float.pi / 12) }
        if separated { rays.removeAll() } else { rays.append(ray) }
      }
      stillCount += 1
      epoch = time
      filledBins |= 1 << bin
      binWeights[bin] = 1
    }
    fileprivate(set) var epoch = -Double.infinity
    enum CodingKeys: String, CodingKey { case key, centre, normal, filledBins, binWeights, stillCount, separated }

  }

  public let rule: MeshCoverageRule
  private var slots: [SIMD3<Int32>] = []
  /// Indexes kept with `slots` and `cells`, so a realign touches only the moved anchors' cells.
  private var slotOf: [SIMD3<Int32>: Int] = [:]
  private var owned: [UUID: Set<SIMD3<Int32>>] = [:]
  private var candidate = 0
  /// Cells the last realign visited. Bounded by the changed anchors' cells, not the scan.
  public private(set) var realignWork = 0
  public private(set) var cells: [SIMD3<Int32>: Cell] = [:]
  public init(rule: MeshCoverageRule = .model()) {
    self.rule = rule
  }

  public func opacity(at point: SIMD3<Float>) -> Float {
    guard meshDot(point, point) < 1e12, let cell = cells[rule.key(point)] else { return 1 }
    return cell.stillOpacity
  }

  /// A dry run powers shutter admission. Only an accepted JPEG commits evidence.
  @discardableResult public mutating func still(
    point: SIMD3<Float>, normal: SIMD3<Float>, camera: SIMD3<Float>, time: Double,
    focalPixels: Float, blurPixels: Float, commit: Bool, anchor: UUID? = nil
  ) -> Bool {
    guard time.isFinite, focalPixels > 0, focalPixels.isFinite,
      blurPixels >= 0, blurPixels < rule.blurLimitPixels,
      meshDot(point, point) < 1e12, meshDot(normal, normal) > 0 else { return false }
    let offset = camera - point
    let distance = sqrt(meshDot(offset, offset))
    guard distance > 0, distance.isFinite else { return false }
    let key = rule.key(point)
    let ray = offset / distance
    let unit = normal / sqrt(meshDot(normal, normal))
    let axis = cells[key]?.normal ?? unit
    let cosine = min(meshDot(ray, axis), meshDot(ray, unit))
    guard cosine >= cos(rule.incidence * .pi / 180),
      distance / (focalPixels * cosine) <= rule.stillDetail,
      let bin = rule.bin(direction: ray, normal: axis) else { return false }
    if let cell = cells[key] {
      guard time > cell.epoch, cell.stillOpacity > 0 else { return false }
      if cell.stillCount >= 3 && cell.filledBins & (1 << bin) != 0 &&
        (cell.separated || !cell.rays.contains { meshDot($0, ray) <= cos(Float.pi / 12) }) {
        return false
      }
    }
    guard commit else { return true }
    if cells[key] == nil {
      guard reserve(key, time: time) else { return false }
      cells[key] = Cell(key: key, centre: (SIMD3<Float>(key) + 0.5) * rule.voxel, owner: anchor, point: point, normal: axis)
      if let anchor { owned[anchor, default: []].insert(key) }
    }
    cells[key]!.addStill(ray: ray, bin: bin, time: time)
    return true
  }

  // At saturation probe one slot per new sample. Keep work bounded and protect
  // the current sweep even if the scene is larger than the coverage log.
  private mutating func reserve(_ key: SIMD3<Int32>, time: Double) -> Bool {
    if slots.count < rule.capacity {
      slotOf[key] = slots.count
      slots.append(key)
      return true
    }
    guard !slots.isEmpty else { return false }
    defer { candidate = (candidate + 1) % slots.count }
    let old = slots[candidate]
    guard time - cells[old]!.epoch > rule.retentionSeconds else { return false }
    if let owner = cells.removeValue(forKey: old)?.owner { owned[owner]?.remove(old) }
    slotOf[old] = nil
    slotOf[key] = candidate
    slots[candidate] = key
    return true
  }

  /// Follow the first contributing anchor across rigid corrections. Re-key
  /// from the observed point, never the quantized centre. At seams keep one
  /// history, so a correction cannot fabricate a second viewpoint.
  /// Only the cells owned by `changed` or `removed` anchors are visited (ARKit nudges
  /// some anchor nearly every frame; walking every cell grew with the scan).
  @discardableResult public mutating func realign(
    changed: Set<UUID>, removed: Set<UUID>,
    transform: (UUID, SIMD3<Float>, Bool) -> SIMD3<Float>
  ) -> Bool {
    realignWork = 0
    guard !cells.isEmpty, !changed.isEmpty || !removed.isEmpty else { return false }
    var moved: [(cell: Cell, slot: Int)] = []
    var freed: [Int] = []
    for id in removed.union(changed).sorted(by: { $0.uuidString < $1.uuidString }) {
      guard let keys = owned.removeValue(forKey: id) else { continue }
      let gone = removed.contains(id)
      for key in keys.sorted(by: { (slotOf[$0] ?? 0) < (slotOf[$1] ?? 0) }) {
        guard var cell = cells.removeValue(forKey: key), let slot = slotOf.removeValue(forKey: key)
        else { continue }
        realignWork += 1
        if gone { freed.append(slot); continue }
        cell.point = transform(id, cell.point, true)
        guard meshDot(cell.point, cell.point) < 1e12 else { freed.append(slot); continue }
        cell.key = rule.key(cell.point)
        cell.centre = (SIMD3<Float>(cell.key) + 0.5) * rule.voxel
        cell.normal = transform(id, cell.normal, false)
        cell.rays = cell.rays.map { transform(id, $0, false) }
        moved.append((cell, slot))
      }
    }
    guard realignWork > 0 else { return false }
    for (cell, slot) in moved.sorted(by: { $0.slot < $1.slot }) {
      let key = cell.key
      if let other = cells[key] {
        // Two histories met in one voxel: keep the richer one, in the other's slot.
        freed.append(slot)
        if other.stillCount > cell.stillCount ||
          (other.stillCount == cell.stillCount && other.epoch >= cell.epoch) { continue }
        if let owner = other.owner { owned[owner]?.remove(key) }
      } else {
        slots[slot] = key
        slotOf[key] = slot
      }
      cells[key] = cell
      if let owner = cell.owner { owned[owner, default: []].insert(key) }
    }
    // Swap-remove vacated slots, highest first, so every moved index stays valid.
    for index in freed.sorted(by: >) {
      let last = slots.count - 1
      if index != last {
        slots[index] = slots[last]
        slotOf[slots[index]] = index
      }
      slots.removeLast()
    }
    candidate = 0
    return true
  }

  public func write(to url: URL) throws {
    try writeCoverageRows(cells.values, to: url)
  }
}
