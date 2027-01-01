import DroneKit
import Foundation

/// Extra veto on voluntary translation. The static map and both measured
/// brake sweeps remain necessary. Neither is evidence of a recent look.
struct RangeSpeed {
  static let commands = [1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1]
  // A picture timestamp is receipt, not exposure. Loss.LinkBudget charges
  // 30 ms camera plus at most 55 ms radio. Only simulation bounds this lag.
  static let captureLag = 0.085
  static let maxAge = 0.5
  static let intrusion = 1.0
  static let approach = 1.4

  private var pending: DepthView?
  private var registered: DepthView?

  // A depth map must first pass Survey.observe. Replace, never fill gaps
  // with another picture. The spin and saved maps cannot start this clock.
  mutating func submit(_ view: DepthView) {
    registered = nil
    pending = view
  }

  mutating func register(_ pose: PoseEstimate, now: Double) {
    defer { pending = nil }
    guard pose.source == .camera, pose.usableLock, let camera = pose.camera, camera.sane,
      (0...0.5).contains(now - pose.time)
    else {
      registered = nil
      return
    }
    if var view = pending {
      guard view.time == pose.time, view.camera == camera,
        let bound = view.positionBound, (0...2).contains(bound)
      else { return }
      view.positionBound = max(bound, pose.positionBound(age: 0))
      registered = view
    }
  }

  func speed(_ request: Point, sweep: BrakeSweep, now: Double) -> Double {
    guard request.sane, request.length >= 0.1, let view = registered,
      now >= view.time, now - view.time + Self.captureLag <= Self.maxAge
    else { return 0 }
    let axis = request / request.length
    let elapsed = now - view.time + Self.captureLag
    for speed in Self.commands where speed <= request.length {
      let stop = sweep.foregroundStop(
        axis: axis, speed: speed, elapsed: elapsed, origin: view.camera.position)
      if Self.sees(view, axis: axis, distance: stop.distance, box: stop.box) { return speed }
    }
    return 0
  }

  /// Project the entire footprint onto the plane normal to travel at
  /// the required wall distance. Require the surrounding pixel rectangle
  /// to be in view, with positive returns beyond that plane on EVERY ray.
  /// Sparse stereo, sky, a dark stripe or an off-axis hole cannot qualify.
  static func sees(_ view: DepthView, axis: Point, distance: Double, box: Point) -> Bool {
    let w = view.width, h = view.height, lens = view.lens
    guard (1...4096).contains(w), (1...4096).contains(h), w * h <= 4_194_304,
      view.metres.count == w * h, view.camera.sane, lens.calibrated,
      (0.04...10).contains(lens.fx), (0.04...10).contains(lens.fy),
      (0...1).contains(lens.cx), (0...1).contains(lens.cy),
      (0...0.25).contains(view.relativeError), let bound = view.positionBound,
      (0...2).contains(bound), box.sane, box.min() > 0, axis.sane,
      abs(axis.length - 1) < 1e-6, (0...12).contains(distance), distance > 0
    else { return false }
    let right = view.camera.rotate([1, 0, 0])
    let down = view.camera.rotate([0, -1, 0])
    let forward = view.camera.rotate([0, 0, -1])
    var x0 = w, x1 = 0, y0 = h, y1 = 0
    let extent = box + bound
    for i in 0..<8 {
      let corner = Point(
        i & 1 == 0 ? extent.x : -extent.x, i & 2 == 0 ? extent.y : -extent.y,
        i & 4 == 0 ? extent.z : -extent.z)
      let target = corner + axis * (distance - (axis * corner).sum())
      let z = (target * forward).sum()
      guard z > 0 else { return false }
      let x = lens.cx + lens.fx * (target * right).sum() / z
      let y = lens.cy + lens.fy * (target * down).sum() / z
      guard (0..<1).contains(x), (0..<1).contains(y) else { return false }
      let col = Int(x * Double(w)), row = Int(y * Double(h))
      x0 = min(x0, col)
      x1 = max(x1, col)
      y0 = min(y0, row)
      y1 = max(y1, row)
    }
    guard x1 > x0, y1 > y0 else { return false }
    let dx = (right * axis).sum() / lens.fx
    let dy = (down * axis).sum() / lens.fy
    let centre = (forward * axis).sum()
    for y in y0...y1 {
      let v = (Double(y) + 0.5) / Double(h) - lens.cy
      let row = centre + dy * v
      for x in x0...x1 {
        let z = Double(view.metres[y * w + x])
        let u = (Double(x) + 0.5) / Double(w) - lens.cx
        let projection = row + dx * u
        guard z > 0, z * hypot(1, hypot(u / lens.fx, v / lens.fy)) <= 12,
          z * projection * (1 - 2 * view.relativeError) - bound > distance
        else { return false }
      }
    }
    return true
  }
}
