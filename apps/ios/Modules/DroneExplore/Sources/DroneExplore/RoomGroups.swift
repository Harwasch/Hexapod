import Foundation

extension RoomView {
  /// Two continuous overlapping bands at one common translation. The
  /// yaw samples supply different frusta, never a second baseline.
  func sweep(start: Double, pitch: Double) -> [RoomView] {
    var result = [RoomView]()
    let tilt = pitch < 0 ? -0.43 : 0.43
    for band in [tilt, -tilt] {
      for step in 0...6 {
        result.append(
          RoomView(
            node: node, position: position, yaw: wrapped(start + Double(step) * .pi / 3),
            pitch: band))
      }
    }
    return result
  }
}

extension RoomTour {
  /// Regroup expensive station changes on the graph of reversible
  /// approaches. Maximise triangle area to avoid collinear witnesses.
  func groups(_ tour: [RoomView], allowed: (Point) -> Bool) -> [RoomView] {
    var proposals = [RoomView]()
    var seen = Set<Point>()
    for v in tour {
      let horizontal = Point(v.position.x - home.x, 0, v.position.z - home.z)
      guard horizontal.length > 0.4 else { continue }
      let direction = horizontal / horizontal.length
      let radii = [min(horizontal.length, 1.12), 0.8, 0.56, 0.4]
      guard let p = radii.map({ home + direction * $0 }).first(where: allowed) else { continue }
      guard seen.insert(p).inserted else { continue }
      proposals.append(RoomView(node: v.node, position: p, yaw: v.yaw, pitch: 0))
    }
    guard proposals.count >= 3 else { return [] }
    var best = 0.0
    var group = [RoomView]()
    for i in proposals.indices {
      let a = proposals[i]
      for j in proposals.indices where j > i {
        let b = proposals[j]
        for k in proposals.indices where k > j {
          let c = proposals[k]
          let area = abs((b.position - a.position).cross(c.position - a.position).y)
          if area > best {
            best = area
            group = [a, b, c]
          }
        }
      }
    }
    return group
  }
}
