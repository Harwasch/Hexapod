import DroneKit
import Foundation

@testable import DroneExplore

/// Read-only provenance for G's 16 cm volume. Tiles stores only a solid
/// bit. Mirror Survey.observe's blocked votes from accepted depths, then
/// consult the LIVE snapshot for whether each cell is still closed.
final class HoverHistory {
  private var mesh: Volume?
  private var source = [Key: String]()
  private var last = -Double.infinity
  private let launch: P

  init(_ scan: SpinScan, space: ScanSpace) throws {
    launch = scan.launch.position
    for frame in scan.keyframes { observe(frame.depth, spin: true) }
    var geometry = Volume(space: space, launch: launch)
    try geometry.mesh(scan)
    // Mesh is integrated after spin. Later flight votes supersede both.
    for k in Array(source.keys) where geometry.state(k) == .solid { source[k] = "mesh hit" }
    mesh = geometry
  }

  func accepted(_ view: DepthView, map: any FreeSpace) {
    guard view.time > last, (map as? Volume)?.observation == view.time else { return }
    last = view.time
    observe(view)
  }

  func observe(_ view: DepthView, spin: Bool = false) {
    let w = view.width
    let h = view.height
    let lens = view.lens
    let camera = view.camera
    guard (1...8192).contains(w), (1...8192).contains(h), view.metres.count == w * h,
      camera.sane, (0.04...10).contains(lens.fx), (0.04...10).contains(lens.fy),
      (0...1).contains(lens.cx), (0...1).contains(lens.cy), lens.calibrated,
      (0...0.25).contains(view.relativeError), view.time.isFinite, view.poles.count <= 32,
      let bound = view.positionBound, (0...2).contains(bound)
    else { return }
    guard view.poles.allSatisfy({ ($0 * $0).sum() < 1e8 }) else { return }
    let p = camera.position
    let dx = camera.rotate([1, 0, 0])
    let dy = camera.rotate([0, -1, 0])
    let axis = camera.rotate([0, 0, -1])
    let detailed = spin || (axis.y < -0.94 && (p - launch).norm < 2.5)
    let step = max(1, Int(ceil(sqrt(Double(w * h) / (detailed ? 12000 : 4000)))))
    var hits = Set<Key>()
    for y in stride(from: 0, to: h, by: step) {
      let row = axis + dy * (((Double(y) + 0.5) / Double(h) - lens.cy) / lens.fy)
      for x in stride(from: 0, to: w, by: step) {
        let z = Double(view.metres[y * w + x])
        guard z > 0, z <= 12 else { continue }
        let ray = (row + dx * (((Double(x) + 0.5) / Double(w) - lens.cx) / lens.fx)) * z
        let d = ray.norm
        guard d > 0, d <= 12 else { continue }
        hits.insert(Key(p + ray))
        let u = ray / d
        var s = max(0, d * (1 - 2 * view.relativeError) - bound)
        while s <= d * (1 + 2 * view.relativeError) + bound {
          let key = Key(p + u * s)
          source[key] = "uncertainty band"
          s += Key.size * 0.5
        }
      }
    }
    // A direct return beats an overlapping band in the same observation.
    for k in hits { source[k] = "hit" }
  }

  func reason(_ k: Key, map: Volume) -> String {
    if map.lintels.contains(k.column) { return "lintel" }
    if map.state(k) == .solid {
      if let vote = source[k] { return vote }
      return mesh?.state(k) == .solid ? "mesh hit" : "solid"
    }
    return map.allowed[k.column] == false ? "outside map" : "unknown"
  }
}

struct HoverClosure: Encodable {
  static let label = "hover place not proved free"
  let origin: P
  let size = Key.size
  var cells = [String: [SIMD3<Int32>]]()
  var boundary: String?

  init(_ p: P, _ probe: Sweep, map: Volume, history: HoverHistory?) {
    origin = p
    let h = probe.half
    let end = p + probe.unit * probe.limit
    guard p.sane, h.sane, h.min() >= 0, h.max() <= 10,
      probe.unit == P(0, 1, 0), probe.limit == 0.001, probe.proved == 0
    else {
      boundary = "invalid probe"
      return
    }
    if p.y - h.y <= map.space.floor {
      boundary = "floor"
      return
    }
    if end.y + h.y >= min(map.limit, map.space.ceiling) {
      boundary = "ceiling"
      return
    }
    if !map.permitted(p, end, h) {
      boundary = "permission"
      return
    }
    if map.atlas != nil {
      boundary = "survey grid"
      return
    }
    let lo = Key(p - h)
    let hi = Key(end + h)
    for x in lo.x...hi.x {
      for z in lo.z...hi.z {
        for y in lo.y...hi.y {
          let k = Key(x, y, z)
          guard !map.open(k, lifting: false) else { continue }
          let why = history?.reason(k, map: map) ?? "unclassified"
          cells[why, default: []].append([x, y, z])
        }
      }
    }
    if cells.isEmpty { boundary = "unresolved" }
  }
}
