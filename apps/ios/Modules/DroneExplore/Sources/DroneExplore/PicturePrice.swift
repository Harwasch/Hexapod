import Foundation

/// Centre of a rectilinear image. Charge the two image motions in the
/// same direction. This estimates photographic value, never clear air.
struct PicturePrice {
  let focal, exposure: Double
  func smear(depth: Double, lateral: Double, angular: Double) -> Double {
    guard depth > 0 else { return .infinity }
    return focal * exposure * (abs(lateral) / depth + abs(angular))
  }
}

extension RoomTour {
  /// The first pass is immutable. Add closed loops using only the spare
  /// time. The pilot still prices the proved route on every picture.
  func passes(_ sketch: RoomSketch, map: Volume, seconds: Double) -> [RoomRoute] {
    guard let first = plan(sketch, map: map), first.seconds <= seconds else { return [] }
    var result = [first]
    var used = first.seconds
    var taken = first.views
    while used < seconds, !wide,
      let loop = plan(sketch, map: map, detailAfter: taken),
      !loop.views.isEmpty, loop.seconds > 0, used + loop.seconds <= seconds
    {
      result.append(loop)
      used += loop.seconds
      taken += loop.views
    }
    return result
  }

  /// Project onto the uppermost observed upward faces. Select fresh
  /// witnesses for 2.5 mm/pixel, preferring spread and image overlap.
  func detail(_ views: [RoomView], _ patches: [RoomPatch], after earlier: [RoomView]) -> [RoomView]
  {
    let camera = PicturePrice(focal: 3840 * profile.lens.fx, exposure: 1.0 / 120)
    var highest = [Key: Int]()
    for (j, patch) in patches.enumerated() where patch.normal.y > 0.6 {
      let key = Key(patch.centre / 2).column
      if let k = highest[key], patches[k].centre.y >= patch.centre.y { continue }
      highest[key] = j
    }
    let targets = Set(highest.values)
    func useful(_ view: RoomView) -> [Int] {
      view.hits.filter { j in
        guard targets.contains(j) else { return false }
        let d = view.position - patches[j].centre
        return (d * d).sum() <= 0.0025 * camera.focal * (d * patches[j].normal).sum()
      }
    }
    var first = [Int: Point]()
    var done = Set<Int>()
    var previous = Set<Int>()
    func add(_ view: RoomView, _ hits: [Int]) {
      previous = Set(hits)
      for j in hits where !done.contains(j) {
        let d = view.position - patches[j].centre
        if let ray = first[j] {
          if (ray * d).sum() <= cos(.pi / 12) * d.length { done.insert(j) }
        } else {
          first[j] = d / d.length
        }
      }
    }
    // Patch indices are local to one sketch. Reproject every earlier
    // camera after a map update rather than carrying indices across it.
    for v in earlier {
      let right = Point(cos(v.yaw), 0, sin(v.yaw))
      let front = Point(sin(v.yaw) * cos(v.pitch), sin(v.pitch), -cos(v.yaw) * cos(v.pitch))
      let up = right.cross(front)
      var reprojection = v
      reprojection.hits = targets.filter { j in
        let d = patches[j].centre - v.position
        let depth = (front * d).sum()
        return (0.35...5).contains(d.length)
          && abs((right * d).sum()) * profile.lens.fx < 0.5 * depth
          && abs((up * d).sum()) * profile.lens.fy < 0.5 * depth
      }.sorted()
      add(v, useful(reprojection))
    }
    var candidates = [(RoomView, [Int])]()
    for view in views where view.pitch < 0 {
      let hits = useful(view)
      if !hits.isEmpty { candidates.append((view, hits)) }
    }
    var selected = [RoomView]()
    while !candidates.isEmpty {
      var best = 0.0
      var choice = 0
      for (i, pair) in candidates.enumerated() {
        var score = 0.0
        var overlap = 0
        for j in pair.1 {
          if previous.contains(j) { overlap += 1 }
          if done.contains(j) { continue }
          let d = pair.0.position - patches[j].centre
          let cosine = first[j].map { ($0 * d).sum() / d.length } ?? 1
          if first[j] != nil && cosine > cos(.pi / 12) { continue }
          let spread = sqrt(max(0, 1 - cosine * cosine))
          let blur = camera.smear(depth: d.length, lateral: DriftControl.stop, angular: 0)
          score += patches[j].area * (first[j] == nil ? 0.25 : 1 + spread) / max(1, blur)
        }
        score *= 1 + Double(overlap) / Double(pair.1.count)
        if score > best {
          best = score
          choice = i
        }
      }
      if best == 0 { break }
      let (view, hits) = candidates.remove(at: choice)
      selected.append(view)
      add(view, hits)
    }
    return selected
  }
}
