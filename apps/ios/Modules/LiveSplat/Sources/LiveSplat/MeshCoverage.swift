import Foundation

/// Lengths in metres, angles in degrees, motion blur in recorded-image pixels.
public struct MeshCoverageRule: Sendable {
  /// nil selects the continuous video rule. Still detail is metres per sensor pixel.
  public var stillDetail: Float?
  public static func model(detail: Float = 0.001) -> Self {
    var rule = Self()
    rule.stillDetail = detail
    rule.blurLimitPixels = 2
    return rule
  }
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
  public var hintTimeConstant: Double = 0.20
  // Widths, period and radius are in drawable pixels.
  public var stripeWidth: Float = 4
  public var stripePeriod: Float = 16
  public var stripeAlpha: Float = 1
  public var dimFactor: Float = 0.55
  public var edgeWidth: Float = 1.5
  public var edgeAlpha: Float = 0.75
  public var outlineWidth: Float = 2
  public var outlineThreshold: Float = 0.125
  public var dotRadius: Float = 3
  public var crawlHz: Double = 1
  public var red = SIMD3<Float>(232, 37, 26) / 255

  var stripeStyle: SIMD4<Float> { SIMD4(stripeWidth, stripePeriod, stripeAlpha, dimFactor) }
  var edgeStyle: SIMD4<Float> { SIMD4(edgeWidth, edgeAlpha, outlineWidth, outlineThreshold) }

  func crawlOffset(time: Double, reduceMotion: Bool) -> Float {
    // Reduce in Double first so sub-pixel steps survive long uptimes.
    reduceMotion ? 0 : Float((time * crawlHz).truncatingRemainder(dividingBy: 1)) * stripePeriod
  }

  public var capacity = 200_000
  public var retentionSeconds: Double = 5
  public init() {}

  func hintBlend(elapsed: Double) -> Float {
    Float(1 - exp(-max(0, elapsed) / hintTimeConstant))
  }

  public func key(_ p: SIMD3<Float>) -> SIMD3<Int32> {
    // Share the exact Float reciprocal with Metal. A fast GPU division at
    // a cell boundary could otherwise round to the neighbouring key.
    let scaled = stillDetail == nil ? p / voxel : p * (1 / voxel)
    return SIMD3(Int32(floor(scaled.x)), Int32(floor(scaled.y)), Int32(floor(scaled.z)))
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

  private static let midpoints: [SIMD2<Float>] = (0..<ringSectors).map {
    let angle = (Double($0) + 0.5) * 2 * .pi / Double(ringSectors)
    return SIMD2(Float(cos(angle)), Float(sin(angle)))
  }

  fileprivate func target(normal: SIMD3<Float>, ray: SIMD3<Float>, filled: UInt8) -> SIMD3<Float> {
    guard filled & 1 != 0 else { return normal }
    let axis = tangent(to: normal)
    let u = axis / sqrt(meshDot(axis, axis))
    let v = meshCross(normal, u)
    let x = meshDot(ray, u), y = meshDot(ray, v)
    // All candidates have the same polar angle. Maximise the azimuthal
    // dot product, with a stable first-sector tie break straight on.
    var best = -Float.infinity
    var sector = SIMD2<Float>.zero
    for (i, centre) in Self.midpoints.enumerated() where filled & (2 << i) == 0 {
      let score = x * centre.x + y * centre.y
      if score > best {
        best = score
        sector = centre
      }
    }
    let angle = (centreDegrees + min(incidence, ringOuterDegrees)) * .pi / 360
    return normal * cos(angle) + (u * sector.x + v * sector.y) * sin(angle)
  }
}

func meshDot(_ a: SIMD3<Float>, _ b: SIMD3<Float>) -> Float {
  a.x*b.x + a.y*b.y + a.z*b.z
}

public enum MeshHint: Equatable, Sendable {
  case none, diagonal, closer, move(SIMD3<Float>)

  var direction: SIMD3<Float>? {
    if case let .move(vector) = self { return vector }
    return nil
  }

  func smoothed(from previous: Self, blend: Float) -> Self {
    guard let a = previous.direction, let b = direction,
      meshDot(a, b) > -0.99 else { return self }  // Don't get stuck on opposite vectors.
    let mixed = a + (b - a) * blend
    return .move(mixed / sqrt(meshDot(mixed, mixed)))
  }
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
      lastVisible = time
      filledBins |= 1 << bin
      binWeights[bin] = 1
    }
    fileprivate var lastVisible = -Double.infinity
    fileprivate(set) var epoch = -Double.infinity
    enum CodingKeys: String, CodingKey { case key, centre, normal, filledBins, binWeights, stillCount, separated }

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
  /// Indexes kept with `slots` and `cells`, so a realign touches only the moved anchors' cells.
  private var slotOf: [SIMD3<Int32>: Int] = [:]
  private var owned: [UUID: Set<SIMD3<Int32>>] = [:]
  private var candidate = 0
  /// Cells the last realign visited. Bounded by the changed anchors' cells, not the scan.
  public private(set) var realignWork = 0
  private(set) var fadeRevision = 0
  public private(set) var cells: [SIMD3<Int32>: Cell] = [:]
  public init(rule: MeshCoverageRule = .init()) {
    self.rule = rule
  }

  public func opacity(at point: SIMD3<Float>) -> Float {
    guard meshDot(point, point) < 1e12, let cell = cells[rule.key(point)] else { return 1 }
    return rule.stillDetail == nil ? rule.opacity(filledBins: cell.filledBins) : cell.stillOpacity
  }

  /// A dry run powers shutter admission. Only an accepted JPEG commits evidence.
  @discardableResult public mutating func still(
    point: SIMD3<Float>, normal: SIMD3<Float>, camera: SIMD3<Float>, time: Double,
    focalPixels: Float, blurPixels: Float, commit: Bool, anchor: UUID? = nil
  ) -> Bool {
    guard let detail = rule.stillDetail, time.isFinite, focalPixels > 0, focalPixels.isFinite,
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
      distance / (focalPixels * cosine) <= detail,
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
    fadeRevision += 1
    return true
  }

  /// Supply a facing normal only on a depth-confirmed hit. A distant hit can
  /// request a closer look without taking a slot in the in-range coverage log.
  public func hint(at point: SIMD3<Float>, camera: SIMD3<Float>,
    visibleNormal: SIMD3<Float>? = nil, blurPixels: Float = .infinity) -> MeshHint
  {
    guard meshDot(point, point) < 1e12 else { return .diagonal }
    let cell = cells[rule.key(point)]
    let filled = cell?.filledBins ?? 0
    let need = rule.opacity(filledBins: filled)
    guard need > 0 else { return .none }
    let offset = camera - point
    let distance = sqrt(meshDot(offset, offset))
    guard distance > 0, distance.isFinite else { return .diagonal }
    let ray = offset / distance
    // Would the same sharp ray at full weight actually reduce need?
    if distance > rule.fullWeight, blurPixels >= 0, blurPixels < rule.blurLimitPixels,
      let visibleNormal, meshDot(visibleNormal, visibleNormal) > 0
    {
      let unit = visibleNormal / sqrt(meshDot(visibleNormal, visibleNormal))
      let axis = cell.flatMap { $0.epoch.isFinite ? $0.normal : nil } ?? unit
      let cosine = min(meshDot(ray, unit), meshDot(ray, axis))
      if rule.weight(distance: distance, cosine: cosine) < rule.minimumBinWeight,
        rule.weight(distance: rule.fullWeight, cosine: cosine) >= rule.minimumBinWeight,
        let bin = rule.bin(direction: ray, normal: axis),
        rule.opacity(filledBins: filled | (1 << bin)) < need
      {
        return .closer
      }
    }
    guard let cell, filled != 0 else { return .diagonal }
    // Move to the target ray at the current radius, not out along the ray.
    let delta = rule.target(normal: cell.normal, ray: ray, filled: filled) - ray
    let length = sqrt(meshDot(delta, delta))
    return length > 0 ? .move(delta / length) : .diagonal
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
    guard time - cells[old]!.lastVisible > rule.retentionSeconds else { return false }
    if let owner = cells.removeValue(forKey: old)?.owner { owned[owner]?.remove(old) }
    fadeRevision += 1
    slotOf[old] = nil
    slotOf[key] = candidate
    slots[candidate] = key
    return true
  }

  /// One contribution per visible voxel per frame, even across anchor seams.
  /// Zero-credit cells are useful negative evidence in the holdout log.
  @discardableResult public mutating func observe(
    point: SIMD3<Float>, normal: SIMD3<Float>, camera: SIMD3<Float>, time: Double,
    blurPixels: Float, anchor: UUID? = nil
  ) -> Float {
    let offset = camera - point
    let distance = sqrt(meshDot(offset, offset))
    guard rule.stillDetail == nil, distance > 0, distance < rule.range, time.isFinite,
      meshDot(point, point) < 1e12, meshDot(normal, normal) > 0,
      meshDot(normal, normal).isFinite else { return opacity(at: point) }
    let key = rule.key(point)
    let unit = normal / sqrt(meshDot(normal, normal))
    if cells[key] == nil {
      guard reserve(key, time: time) else { return 1 }
      cells[key] = Cell(key: key, centre: (SIMD3<Float>(key) + 0.5) * rule.voxel, owner: anchor, point: point, normal: unit)
      if let anchor { owned[anchor, default: []].insert(key) }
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
    fadeRevision += 1
    return true
  }

  /// Other batches can change a shared voxel after its vertices were packed.
  /// Copy only on a changed fade, leaving previous draw submissions immutable.
  func refreshedVertices(_ points: UnsafeBufferPointer<ScanVertex>) -> [ScanVertex]? {
    refreshedVertices(points, world: { $0 })
  }

  func refreshedVertices(_ points: UnsafeBufferPointer<ScanVertex>, world: (SIMD3<Float>) -> SIMD3<Float>) -> [ScanVertex]? {
    var updated: [ScanVertex]?
    for (i, point) in points.enumerated() {
      let fade = opacity(at: world(point.position))
      if fade != point.fade {
        if updated == nil { updated = Array(points) }
        // Another batch earned this bin. Don't keep directing the phone
        // toward it before this vertex gets its next observation turn.
        updated?[i] = ScanVertex(point.position, fade: fade)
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
