import Foundation

/// A recording owns one map. Only the shutter's separate JPEG evidence follows mesh anchors.
public struct ScanCoverage: Sendable {
  public static let cellMetres: Float = 0.10
  public static let rangeMetres: Float = 4.5
  public static let incidenceDegrees: Float = 80
  public static let minimumCosine = cos(incidenceDegrees * .pi / 180)
  public static let blurLimitPixels: Float = 4
  public static let dwellSeconds = 0.25
  // The 12 Hz worker can sample alternate frames of a 15 Hz stream. Credit
  // at most one such frame, even across a stall or a tracking interruption.
  private static let frameLimit = 2.0 / 15

  public typealias Key = SIMD3<Int32>
  static let hashFactors = Key(73856093, 19349663, 83492791)
  struct Look: Sendable {
    var dwell = 0.0
    var last = -Double.infinity
    var cleared: Double?
    var pending = true
    var baseline: Float = 0
    var firstCamera = SIMD3<Float>.zero
    var direction = SIMD3<Float>.zero
  }
  private var frameTime: Double?
  private var frameSeconds = 0.0
  private var seen: [Key: Look] = [:]
  public var seenCount: Int { seen.count }
  public private(set) var clearedCount = 0
  public private(set) var tintClearedCount = 0
  public private(set) var leanCount = 0
  public var revision: Int { clearedCount + tintClearedCount }
  public var fraction: Double { Double(clearedCount) / Double(max(1, seenCount)) }
  private(set) var origin: Double?
  private(set) var slots = [SIMD4<Int32>](repeating: .zero, count: 16)
  private(set) var pendingTint: [UInt32] = [0]
  private var publishedCount = 0
  private var publishedAt = -Double.infinity
  private var changes: [Key] = []
  private var fading: [SIMD4<Int32>] = []
  public init() {}

  public static func key(_ point: SIMD3<Float>) -> Key {
    let p = point * (1 / cellMetres)
    return Key(Int32(floor(p.x)), Int32(floor(p.y)), Int32(floor(p.z)))
  }

  /// Depth establishes visibility. The normal's winding is immaterial.
  public mutating func observe(point: SIMD3<Float>, normal: SIMD3<Float>, camera: SIMD3<Float>,
    time: Double, blurPixels: Float, interior: Bool = true)
  {
    let ray = camera - point
    let d2 = meshDot(ray, ray)
    guard time.isFinite, meshDot(point, point) < 1e12, d2 > 0, d2.isFinite else { return }
    // All pixels share the depth frame's duration. Time since the last
    // visit to this particular cell includes time looking elsewhere.
    if let previous = frameTime {
      guard time >= previous else { return }
      if time > previous { frameSeconds = min(time - previous, Self.frameLimit) }
    } else {
      origin = time
    }
    frameTime = time
    let key = Self.key(point)
    var look = seen[key] ?? Look()
    guard look.cleared == nil || look.pending, time > look.last else { return }
    let n2 = meshDot(normal, normal)
    guard interior, d2 <= Self.rangeMetres * Self.rangeMetres, n2 > 0, n2.isFinite,
      abs(meshDot(ray, normal)) >= Self.minimumCosine * sqrt(d2 * n2),
      blurPixels >= 0, blurPixels < Self.blurLimitPixels
    else {
      // An invalid first sample still belongs in the denominator. Another pixel
      // in the same frame may supply a better tangent at a depth boundary.
      if seen[key] == nil { seen[key] = look }
      return
    }
    look.dwell += frameSeconds
    if look.baseline == 0 {
      look.firstCamera = camera
      look.direction = ray / sqrt(d2)
      // z² · 0.3 px / (1440 px · baseline) = 10 mm. Capping at 30 cm
      // accepts about 14 mm at 4.5 m so a far wall takes only one step.
      look.baseline = max(0.06, min(0.30, d2 / 48))
    } else if look.pending {
      let delta = camera - look.firstCamera
      let side = delta - look.direction * meshDot(delta, look.direction)
      let side2 = meshDot(side, side)
      let step = side2 >= look.baseline * look.baseline
      if step || (d2 <= 1.2 * 1.2 && side2 >= 0.03 * 0.03 && look.dwell >= 1) {
        look.pending = false
        if !step { leanCount += 1 }
        if look.cleared != nil {
          let i = Self.slot(key, in: slots)
          pendingTint[i / 32] &= ~(1 << (i % 32))
          tintClearedCount += 1
          if publishedCount > 0 { changes.append(key) }
        }
      }
    }
    look.last = time
    if look.cleared == nil && look.dwell >= Self.dwellSeconds {
      look.cleared = time
      clearedCount += 1
      // A second position earned before colour needs neither a tint nor a fade.
      if !look.pending { tintClearedCount += 1 }
      if clearedCount * 2 > slots.count {
        let old = slots, bits = pendingTint
        slots = Array(repeating: .zero, count: old.count * 2)
        pendingTint = Array(repeating: 0, count: slots.count / 32)
        for (i, entry) in old.enumerated() where entry.w != 0 {
          insert(entry, pending: bits[i / 32] & (1 << (i % 32)) != 0)
        }
      }
      // Relative time preserves sub-frame precision on phones with long uptime.
      // The first clear is strictly later than the first observation (zero = empty).
      insert(SIMD4(key, Int32(bitPattern: Float(time - origin!).bitPattern)), pending: look.pending)
    }
    seen[key] = look
  }

  private static func slot(_ key: Key, in table: [SIMD4<Int32>]) -> Int {
    let bits = key &* hashFactors
    let hash = bits.x ^ bits.y ^ bits.z
    var i = Int(hash) & (table.count - 1)
    while table[i].w != 0 && Key(table[i].x, table[i].y, table[i].z) != key {
      i = (i + 1) & (table.count - 1)
    }
    return i
  }

  private mutating func insert(_ entry: SIMD4<Int32>, pending: Bool) {
    let i = Self.slot(Key(entry.x, entry.y, entry.z), in: slots)
    slots[i] = entry
    if pending { pendingTint[i / 32] |= 1 << (i % 32) }
  }

  /// Colour publishes immediately. Batch tint-only changes for at most one
  /// fade, then start their full fade together on the first displayed frame.
  public mutating func publish<T>(at time: Double, _ upload: (ScanCoverage) -> T?) -> T? {
    guard let origin, time.isFinite, time >= publishedAt,
      clearedCount != publishedCount ||
        (!changes.isEmpty && time - publishedAt >= Double(CoverageAppearance.fadeSeconds))
    else { return nil }
    let now = Float(time - origin)
    fading.removeAll { now - Float(bitPattern: UInt32(bitPattern: $0.w)) >= CoverageAppearance.fadeSeconds }
    for key in changes { fading.append(SIMD4(key, Int32(bitPattern: now.bitPattern))) }
    guard let result = upload(self) else {
      fading.removeLast(changes.count)
      return nil
    }
    changes.removeAll(keepingCapacity: true)
    publishedAt = time
    publishedCount = clearedCount
    return result
  }

  // Only the last quarter-second needs a second timestamp. Key by world
  // cell so rehashing the colour table mid-fade cannot move the wash.
  var tintFades: [SIMD4<Int32>] {
    var count = 1
    while count < fading.count * 2 { count *= 2 }
    var table = [SIMD4<Int32>](repeating: .zero, count: count)
    for entry in fading {
      let i = Self.slot(Key(entry.x, entry.y, entry.z), in: table)
      table[i] = entry
    }
    return table
  }

  public func opacity(at point: SIMD3<Float>, time: Double) -> Float {
    guard meshDot(point, point) < 1e12, let start = seen[Self.key(point)]?.cleared else { return 1 }
    return CoverageAppearance.opacity(age: Float(time - start))
  }

  public func write(to url: URL) throws {
    struct Row: Encodable {
      let key: Key
      let cleared: Double?
    }
    try writeCoverageRows(seen.lazy.map { Row(key: $0.key, cleared: $0.value.cleared) }, to: url)
  }
}

func writeCoverageRows<Rows: Sequence>(_ rows: Rows, to url: URL) throws where Rows.Element: Encodable {
  let encoder = JSONEncoder()
  var chunk = Data()
  _ = FileManager.default.createFile(atPath: url.path, contents: nil)
  let file = try FileHandle(forWritingTo: url)
  defer { try? file.close() }
  for row in rows {
    chunk.append(try encoder.encode(row))
    chunk.append(10)
    if chunk.count >= 65536 {
      try file.write(contentsOf: chunk)
      chunk.removeAll(keepingCapacity: true)
    }
  }
  try file.write(contentsOf: chunk)
}
