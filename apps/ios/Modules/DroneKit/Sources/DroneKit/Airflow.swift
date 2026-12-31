import Foundation

/// Optional map evidence for room-air measurements. A sealed cell must be
/// impermeable throughout. A surveyed cell may contain part of a wall, but
/// every bit of air in it must be observed. Any doubt means unknown.
/// This evidence never grants travel. Only freeTravel can do that.
public enum AirCell: Sendable { case sealed, surveyed, unknown }

public protocol AirflowSpace: FreeSpace {
  /// Classify the entire world-axis cube, including its faces.
  func airCell(centre: SIMD3<Double>, halfWidth: Double) -> AirCell
}

enum Airflow {
  typealias Point = SIMD3<Double>

  // Assumed aggregate wash speed, shaped like the simulated obstacle
  // response (0.25/s inside 0.47 m), rounded up to 0.12 m/s at contact.
  // Quantize separation DOWN. Includes unknown surfaces, floor and roof.
  static func wash(at p: Point, excursion: Double, in space: any FreeSpace) -> Double {
    guard excursion.isFinite, excursion >= 0 else { return 0.12 }
    for gap in [0.47, 0.35, 0.20] {
      if space.freeTravel(from: p, along: [1,0,0],
        halfExtents: Point(repeating: excursion + gap), limit: 0.001) == 0.001 {
        return 0.12 * (1 - gap / 0.47)
      }
    }
    return 0.12
  }

  /// A clear halo needs no material labels. Otherwise flood through all
  /// potentially connected air. A solid wall can shield unseen space, a
  /// single open cell to an unobserved room revokes the estimate.
  static func surveyed(at p: Point, radius: Double, in space: any FreeSpace) -> Bool {
    guard radius.isFinite, radius > 0 else { return false }
    if space.freeTravel(from: p, along: [1,0,0],
      halfExtents: Point(repeating: radius), limit: 0.001) == 0.001 { return true }
    guard let map = space as? any AirflowSpace, radius <= 2.5 else { return false }
    // Bounded work, 11³ cells. Partial or thin barriers never close a cell.
    let width = radius / 5
    var stack = [665]
    var seen = [Bool](repeating: false, count: 1331)
    seen[665] = true
    while let i = stack.popLast() {
      let x = i % 11, y = i / 11 % 11, z = i / 121
      let centre = p + Point(Double(x - 5), Double(y - 5), Double(z - 5)) * width
      switch map.airCell(centre: centre, halfWidth: width / 2) {
      case .unknown: return false
      case .sealed:
        if i == 665 { return false }
        continue
      case .surveyed: break
      }
      func visit(_ j: Int) {
        if !seen[j] { seen[j] = true; stack.append(j) }
      }
      if x > 0 { visit(i - 1) }
      if x < 10 { visit(i + 1) }
      if y > 0 { visit(i - 11) }
      if y < 10 { visit(i + 11) }
      if z > 0 { visit(i - 121) }
      if z < 10 { visit(i + 121) }
    }
    return true
  }
}
