import Capture
import Foundation

/// A recording owns one map. Only the shutter's separate JPEG evidence follows mesh anchors.
public struct ScanCoverage: Sendable {
  public static let cellMetres: Float = 0.10
  public static let rangeMetres: Float = 4
  public static let incidenceDegrees: Float = 70
  public static let minimumCosine = cos(incidenceDegrees * .pi / 180)
  public static let blurLimitPixels = Float(MotionBlurMeter.tooFastPixels)
  public static let dwellSeconds = 1.0 / 3
  // MeshAdmission normally runs at 10–12 Hz. Allow one skipped update, never a long absence.
  public static let maximumGap = 0.21

  public typealias Key = SIMD3<Int32>
  private struct Look: Encodable, Sendable {
    var start: Double
    var last: Double
    var cleared: Double?
  }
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
    time: Double, blurPixels: Float)
  {
    let ray = camera - point
    let d2 = meshDot(ray, ray)
    guard time.isFinite, meshDot(point, point) < 1e12, d2 > 0, d2.isFinite else { return }
    let key = Self.key(point)
    if origin == nil { origin = time }
    var look = seen[key] ?? Look(start: time, last: -.infinity)
    guard look.cleared == nil, time > look.last else { return }
    let n2 = meshDot(normal, normal)
    guard d2 <= Self.rangeMetres * Self.rangeMetres, n2 > 0, n2.isFinite,
      abs(meshDot(ray, normal)) >= Self.minimumCosine * sqrt(d2 * n2),
      blurPixels >= 0, blurPixels < Self.blurLimitPixels
    else {
      // An invalid first sample still belongs in the denominator. Another pixel
      // in the same frame may supply a better tangent at a depth boundary.
      if seen[key] == nil { seen[key] = look }
      return
    }
    if time - look.last > Self.maximumGap { look.start = time }
    look.last = time
    if time - look.start >= Self.dwellSeconds {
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
    let hash = (entry.x &* 73856093) ^ (entry.y &* 19349663) ^ (entry.z &* 83492791)
    var i = Int(hash) & (slots.count - 1)
    while slots[i].w != 0 { i = (i + 1) & (slots.count - 1) }
    slots[i] = entry
  }

  public func opacity(at point: SIMD3<Float>, time: Double) -> Float {
    guard let start = seen[Self.key(point)]?.cleared else { return 1 }
    return CoverageAppearance.opacity(age: Float(time - start))
  }

  public func write(to url: URL) throws {
    struct Row: Encodable {
      let key: Key
      let cleared: Double?
    }
    let encoder = JSONEncoder()
    _ = FileManager.default.createFile(atPath: url.path, contents: nil)
    let file = try FileHandle(forWritingTo: url)
    defer { try? file.close() }
    var chunk = Data()
    for (key, look) in seen {
      chunk.append(try encoder.encode(Row(key: key, cleared: look.cleared)))
      chunk.append(10)
      if chunk.count >= 65536 {
        try file.write(contentsOf: chunk)
        chunk.removeAll(keepingCapacity: true)
      }
    }
    try file.write(contentsOf: chunk)
  }
}
