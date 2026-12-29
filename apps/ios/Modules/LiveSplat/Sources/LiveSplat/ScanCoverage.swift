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
  private struct Look: Sendable {
    var dwell = 0.0
    var last = -Double.infinity
    var cleared: Double?
  }
  private var frameTime: Double?
  private var frameSeconds = 0.0
  private var seen: [Key: Look] = [:]
  public var seenCount: Int { seen.count }
  public private(set) var clearedCount = 0
  public var fraction: Double { Double(clearedCount) / Double(max(1, seenCount)) }
  private(set) var origin: Double?
  private(set) var slots = [SIMD4<Int32>](repeating: .zero, count: 16)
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
    guard look.cleared == nil, time > look.last else { return }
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
    look.last = time
    if look.dwell >= Self.dwellSeconds {
      look.cleared = time
      clearedCount += 1
      if clearedCount * 2 > slots.count {
        let old = slots
        slots = Array(repeating: .zero, count: old.count * 2)
        for entry in old where entry.w != 0 { insert(entry) }
      }
      // Relative time preserves sub-frame precision on phones with long uptime.
      // The first clear is strictly later than the first observation (zero = empty).
      insert(SIMD4(key, Int32(bitPattern: Float(time - origin!).bitPattern)))
    }
    seen[key] = look
  }

  private mutating func insert(_ entry: SIMD4<Int32>) {
    let bits = Key(entry.x, entry.y, entry.z) &* Self.hashFactors
    let hash = bits.x ^ bits.y ^ bits.z
    var i = Int(hash) & (slots.count - 1)
    while slots[i].w != 0 { i = (i + 1) & (slots.count - 1) }
    slots[i] = entry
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
