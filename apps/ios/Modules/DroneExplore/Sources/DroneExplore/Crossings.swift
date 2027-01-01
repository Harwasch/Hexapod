import Foundation

/// A camera looking through a voxel, never a vote from the aircraft centre.
/// Even with perfect position a 16 cm cube cannot fit inside the 5.4 cm
/// airframe. Eroding the body by the pose bound only reduces that set.
struct Crossing: Sendable {
  let origin: Point
  let error: Double

  func crosses(_ cell: Key, along ray: Point, clear: Double) -> Bool {
    let offset = cell.centre - origin
    let t = (offset * ray).sum()
    let radius = Key.size / 2
    // clear already subtracts the registration bound and two range sigmas.
    // Account separately for lateral registration and the farthest corner.
    return t > error && clear > t + radius * sqrt(3)
      && (offset - ray * t).length + error < radius
  }

  func independent(of other: Crossing, at cell: Key) -> Bool {
    let d = other.origin - origin
    let view = cell.centre - origin
    let length = view.length
    guard length > error else { return false }
    let axis = view / length
    return (d - axis * (d * axis).sum()).length > Key.size + error + other.error
  }
}

/// Retain the three-view minimum. Even discounting one outlier leaves a
/// pair separated sideways by a full voxel after both position allowances.
/// This is geometric diversity, not a probability of independent errors.
struct Crossings: Sendable {
  private var first: Crossing?
  private var second: Crossing?
  private(set) var complete = false

  mutating func add(_ view: Crossing, at key: Key) {
    guard !complete else { return }
    guard let first else { self.first = view; return }
    guard first.independent(of: view, at: key), view.independent(of: first, at: key) else { return }
    guard let second else { self.second = view; return }
    complete = second.independent(of: view, at: key) && view.independent(of: second, at: key)
  }
}
