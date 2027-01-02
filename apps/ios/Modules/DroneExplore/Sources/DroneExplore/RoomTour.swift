import DroneKit
import Foundation

/// Offline camera proposals. No free-space conformance or flight wishes.
struct RoomTour {
  let mission: Mission
  let profile: DroneProfile
  let home, low, high: Point
  let roof: Bool
  var hull: Point { profile.halfExtents + 0.08 }
  var turnRate: Double {
    VisualGuidance.rate(lens: profile.lens, interval: 0.1, lateral: 0, depth: 1)
  }
  var wide: Bool { (high - low).max() > 12 }

  init?(mission: Mission, profile: DroneProfile, launch: Point, roof: Bool) {
    // This proof handles one axis-aligned rectangle. Never use a bounding
    // rectangle as a replacement for a concave permission or a doorway.
    guard profile.simulated, mission.isConfirmed, mission.scan.count == 1,
      mission.scan == mission.mayFly, let ring = mission.scan.first?.outline, ring.count == 4,
      ring[1] == Flat(ring[2].x, ring[0].y), ring[3] == Flat(ring[0].x, ring[2].y),
      launch.sane, mission.launches.isEmpty || mission.launches.contains(launch)
    else { return nil }
    self.mission = mission
    self.profile = profile
    self.roof = roof
    home = launch + Point(0, 1.2, 0)
    low = Point(ring[0].x, launch.y - profile.halfExtents.y, ring[0].y)
    high = Point(ring[2].x, mission.heightLimit, ring[2].y)
    let span = high - low
    guard span.min() > 0, span.max() <= 150, span.y <= 15,
      turnRate > 0, mission.allows(home, halfExtents: hull)
    else { return nil }
  }

  /// The same look around in a room behind a door, about a place that was already proved there. What
  /// was added is seldom a rectangle, so nothing may be planned from its outline: every leg is still
  /// proved in the map, as in the first room.
  init(_ first: RoomTour, next rooms: [Area], centre: Point) {
    mission = Mission(scan: rooms, mayFly: rooms, heightLimit: first.mission.heightLimit)
    profile = first.profile
    roof = first.roof
    home = centre
    low = centre - Point(1.2, centre.y - first.low.y, 1.2)
    high = Point(centre.x + 1.2, first.high.y, centre.z + 1.2)
  }

  // Flood only the speculative graph. Keep its edges for routing around
  // obstacles. Even an optimistic shortcut must respect the whole permission.
  func solve(
    _ patches: [RoomPatch], detailAfter: [RoomView]? = nil, coveredBy: [RoomView] = [],
    surfaceDetail: Bool = false, surfaceOnly: Bool = false,
    excluding: Set<RoomAttempt> = [], station: (Point) -> Bool = { _ in true },
    clear: (Point, Point) -> Bool,
    visible: (RoomPatch, Point) -> Bool
  ) -> RoomRoute? {
    func connects(_ a: Point, _ b: Point) -> Bool {
      mission.allows(from: a, to: b, halfExtents: hull) && clear(a, b)
    }
    guard connects(home, home) else { return nil }
    let spacing = wide ? 3.0 : 0.8
    let levels = wide ? [0.0, 1.8, 3.4] : [-0.65, 0, 0.8]
    let start = Key(0, wide ? 0 : 1, 0)
    var queue = [start]
    var seen = [start: 0]
    var points = [home]
    var links = [[Int]()]
    var i = 0
    while i < points.count {
      let p = points[i]
      for delta in Key.neighbours {
        let key = queue[i] + delta
        guard levels.indices.contains(Int(key.y)), (seen[key] ?? i + 1) > i else { continue }
        let next =
          home + Point(Double(key.x) * spacing, levels[Int(key.y)], Double(key.z) * spacing)
        guard connects(p, next) else { continue }
        let j = seen[key] ?? points.count
        if j == points.count {
          seen[key] = j
          points.append(next)
          queue.append(key)
          links.append([])
        }
        links[i].append(j)
        links[j].append(i)
      }
      i += 1
    }
    let spatial = surfaceDetail && detailAfter != nil && !wide
    if spatial {
      // Reuse the actual overview baselines, even off the nominal lattice.
      for v in (detailAfter ?? []).prefix(16) {
        for q in [v.position, home + (v.position - home) * 0.6]
        where
          !points.contains(where: { ($0 - q).length < 0.14 }) && connects(home, q)
        {
          links[0].append(points.count)
          links.append([0])
          points.append(q)
        }
      }
    }
    var views = candidates(points, patches, visible, spatial: spatial, station: station)
    // Remove spent proposals before forming pairs. Filtering afterwards
    // could strand the other half and hide a viable alternative.
    if !excluding.isEmpty { views.removeAll { excluding.contains(RoomAttempt($0)) } }
    if !coveredBy.isEmpty {
      var first = [Int: RoomView]()
      var done = Set<Int>()
      for camera in coveredBy {
        for j in patches.indices where !done.contains(j) {
          let patch = patches[j]
          guard camera.sees(patch, lens: profile.lens), visible(patch, camera.position) else {
            continue
          }
          if let prior = first[j] {
            if camera.independent(of: prior, at: patch.centre) { done.insert(j) }
          } else {
            first[j] = camera
          }
        }
      }
      for i in views.indices { views[i].hits.removeAll(where: done.contains) }
    }
    let selected =
      detailAfter.map {
        spatial
          ? surfaceViews(views, patches, after: $0, surfaceOnly: surfaceOnly, visible: visible)
          : detail(views, patches, after: $0)
      } ?? cover(views, patches)
    let ordered = RoomRoute.order(selected, from: home, rate: turnRate)
    var path = [home]
    var previous = 0
    var seconds = 0.0
    let pad = RoomView(node: 0, position: home, yaw: 0, pitch: 0)
    var last = pad
    for view in ordered + [pad] {
      let end = view.node
      var metres = 0.0
      if !connects(points[previous], points[end]) {
        var parent = [Int](repeating: -1, count: points.count)
        parent[previous] = previous
        var search = [previous]
        var index = 0
        while parent[end] < 0 && index < search.count {
          let node = search[index]
          for j in links[node] where parent[j] < 0 {
            parent[j] = node
            search.append(j)
          }
          index += 1
        }
        guard parent[end] >= 0 else { return nil }
        var bends = [end]
        while parent[bends.last!] != previous { bends.append(parent[bends.last!]) }
        while !connects(points[previous], points[end]) {
          guard let j = bends.firstIndex(where: { connects(points[previous], points[$0]) }) else {
            return nil
          }
          let node = bends[j]
          metres += (points[previous] - points[node]).length
          path.append(points[node])
          previous = node
          bends.removeSubrange(j...)
        }
      }
      metres += (points[previous] - view.position).length
      path.append(view.position)
      seconds += last.seconds(to: view, metres: metres, rate: turnRate)
      previous = end
      last = view
    }
    return RoomRoute(
      views: ordered, path: path, seconds: seconds,
      pairedArea: paired(ordered, patches))
  }

  private func candidates(
    _ points: [Point], _ patches: [RoomPatch],
    _ visible: (RoomPatch, Point) -> Bool, spatial: Bool, station: (Point) -> Bool
  ) -> [RoomView] {
    func tile(_ p: Point) -> SIMD2<Int> { SIMD2<Int>((p.flat / 5).rounded(.down)) }
    let bins = Dictionary(grouping: patches.indices, by: { tile(patches[$0].centre) })
    var views = [RoomView]()
    for (i, p) in points.enumerated() where !spatial || station(p) {
      var local = [Int]()
      for x in -1...1 {
        for z in -1...1 {
          for j in bins[tile(p) &+ SIMD2(x, z)] ?? [] {
            let patch = patches[j]
            let d = p - patch.centre
            let r = d.length
            if (0.35...5).contains(r), (d * patch.normal).sum() > 0.15 * r, visible(patch, p) {
              local.append(j)
            }
          }
        }
      }
      let tilts = spatial ? [-1.32, -0.81, -0.4, 0, 0.43, 0.9] : [-1.45, -0.78, 0.0, 0.96]
      for pitch in tilts where profile.gimbalRange.contains(pitch) {
        for k in 0..<(pitch < -1 ? 2 : spatial ? 8 : 4) {
          let yaw = Double(k) * .pi / (spatial && pitch >= -1 ? 4 : 2)
          let right = Point(cos(yaw), 0, sin(yaw))
          let front = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
          let up = right.cross(front)
          let lens = profile.lens
          let hits = local.filter { j in
            let d = patches[j].centre - p
            let depth = (d * front).sum()
            return abs((d * right).sum()) * lens.fx < 0.5 * depth
              && abs((d * up).sum()) * lens.fy < 0.5 * depth
          }
          if !hits.isEmpty {
            views.append(RoomView(node: i, position: p, yaw: yaw, pitch: pitch, hits: hits))
          }
        }
      }
    }
    return views
  }

  // Maintain marginal area through the inverse visibility list. Each
  // patch changes price only twice, independent of the size of the lot.
  private func cover(_ views: [RoomView], _ patches: [RoomPatch]) -> [RoomView] {
    var gain = [Double](repeating: 0, count: views.count)
    var observers = [[Int]](repeating: [], count: patches.count)
    for (i, view) in views.enumerated() {
      for j in view.hits {
        gain[i] += patches[j].area
        observers[j].append(i)
      }
    }
    var first = [Int](repeating: -1, count: patches.count)
    // Any real gain is at least one patch. Ignore roundoff after cancelling
    // all contributions instead of selecting thousands of empty views.
    let minimum = (patches.map(\.area).min() ?? 0) / 2
    var useful = Set<Int>()
    var order = [Int]()
    while true {
      var best = minimum
      var winner = -1
      for i in gain.indices where gain[i] > best {
        best = gain[i]
        winner = i
      }
      if winner < 0 { break }
      gain[winner] = -.infinity
      order.append(winner)
      for j in views[winner].hits where first[j] != -2 {
        let patch = patches[j]
        let previous = first[j]
        if previous == -1 {
          first[j] = winner
          for i in observers[j] {
            let other = views[i].independent(of: views[winner], at: patch.centre)
            gain[i] += patch.area * (other ? 2 : -1)
          }
        } else if views[winner].independent(of: views[previous], at: patch.centre) {
          first[j] = -2
          useful.insert(previous)
          useful.insert(winner)
          for i in observers[j] where views[i].independent(of: views[previous], at: patch.centre) {
            gain[i] -= 3 * patch.area
          }
        }
      }
    }
    return order.filter { useful.contains($0) }.map { views[$0] }
  }

  private func paired(_ views: [RoomView], _ patches: [RoomPatch]) -> Double {
    var first = [Int](repeating: -1, count: patches.count)
    var area = 0.0
    for (i, view) in views.enumerated() {
      for j in view.hits where first[j] != -2 {
        if first[j] == -1 {
          first[j] = i
        } else if view.independent(of: views[first[j]], at: patches[j].centre) {
          area += patches[j].area
          first[j] = -2
        }
      }
    }
    return area
  }
}
