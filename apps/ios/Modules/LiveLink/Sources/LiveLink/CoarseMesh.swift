import Foundation

extension Packet {
  /// Collapse nearby vertices to an original vertex nearest each grid point.
  /// Four packets of at most 90 unshared faces fit in 4 × (22 + 90 × 42) bytes.
  public func coarseMesh() -> Packet {
    let limit = 90
    var result = Packet(.add, ms: ms)
    result.anchor = anchor
    result.color = color
    guard values.count.isMultiple(of: 3), indices.count.isMultiple(of: 3),
      indices.allSatisfy({ Int($0) < values.count / 3 })
    else { return result }
    let points = stride(from: 0, to: values.count, by: 3).map {
      SIMD3<Float>(values[$0], values[$0 + 1], values[$0 + 2])
    }
    guard let first = points.first,
      points.allSatisfy({ $0.x.isFinite && $0.y.isFinite && $0.z.isFinite })
    else { return result }
    let low = points.reduce(first, pointwiseMin)
    let high = points.reduce(first, pointwiseMax)
    let span = (high - low).max()
    if span > 0 && span.isFinite {
      var grid = [SIMD3<Int32>: UInt16]()
      var distance = [Float]()
      var remap = [UInt16]()
      for p in points {
        let scaled = (p - low) / span * 6
        let centre = scaled.rounded(.toNearestOrAwayFromZero)
        let delta = scaled - centre
        let d = (delta * delta).sum()
        let key = SIMD3<Int32>(centre)
        let i = grid[key] ?? UInt16(grid.count)
        if grid[key] == nil {
          grid[key] = i
          distance.append(.infinity)
          result.values += [0, 0, 0]
        }
        if d < distance[Int(i)] {
          distance[Int(i)] = d
          for axis in 0..<3 { result.values[Int(i) * 3 + axis] = p[axis] }
        }
        remap.append(i)
      }
      for i in stride(from: 0, to: indices.count, by: 3) {
        let a = remap[Int(indices[i])]
        let b = remap[Int(indices[i + 1])]
        let c = remap[Int(indices[i + 2])]
        if a != b && b != c && c != a { result.indices += [a, b, c] }
      }
      if !result.indices.isEmpty && result.indices.count <= 3 * limit
        && result.values.count <= 9 * limit
      {
        return result
      }
    }
    // Disconnected, dense or thin geometry: sample whole original triangles.
    result.values.removeAll()
    result.indices.removeAll()
    let count = min(limit, indices.count / 3)
    for face in 0..<count {
      let start = (face * (indices.count / 3) / count) * 3
      for index in indices[start..<(start + 3)] {
        let p = points[Int(index)]
        result.indices.append(UInt16(result.indices.count))
        result.values += [p.x, p.y, p.z]
      }
    }
    return result
  }
}
