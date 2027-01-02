import Foundation

extension RoomTour {
  /// Rebuild the first sharp bearing from the actual cameras on each new
  /// sketch. A turn at the same point can never buy another bearing.
  func surfaceViews(
    _ views: [RoomView], _ patches: [RoomPatch], after earlier: [RoomView], fine: Bool = false,
    surfaceOnly: Bool = false,
    visible: (RoomPatch, Point) -> Bool
  ) -> [RoomView] {
    let camera = PicturePrice(focal: 3840 * profile.lens.fx, exposure: 1.0 / 120)
    let threshold = cos(Double.pi / 12)
    struct Witness {
      let ray: Point
      let quality: Double
    }
    func witness(_ p: Point, _ j: Int) -> Witness? {
      let d = p - patches[j].centre
      let r = d.length
      let blur = camera.smear(depth: r, lateral: DriftControl.stop, angular: 0)
      guard blur <= 1 else { return nil }
      let ray = d / r
      let resolution = camera.focal * 0.0025 * (ray * patches[j].normal).sum() / r
      if fine && resolution < 1 { return nil }
      return Witness(ray: ray, quality: (1 + min(1, resolution)) / (1 + blur))
    }
    var first = [Point?](repeating: nil, count: patches.count)
    var paired = Set<Int>()
    func observe(_ j: Int, _ ray: Point) {
      if let a = first[j] {
        if (ray * a).sum() <= threshold { paired.insert(j) }
      } else {
        first[j] = ray
      }
    }
    for v in earlier {
      for j in patches.indices where !paired.contains(j) {
        if v.sees(patches[j], lens: profile.lens), visible(patches[j], v.position),
          let w = witness(v.position, j)
        {
          observe(j, w.ray)
        }
      }
    }
    // Store the inverse list so only changed patches need repricing.
    var options = [[(Int, Witness)]](repeating: [], count: patches.count)
    var gains = [Double](repeating: 0, count: views.count)
    for (i, v) in views.enumerated() {
      for j in v.hits where !paired.contains(j) {
        if let w = witness(v.position, j) { options[j].append((i, w)) }
      }
    }
    func value(_ w: Witness, _ a: Point?) -> Double {
      guard let a else { return w.quality * 0.24 }
      let dot = (w.ray * a).sum()
      return dot <= threshold ? w.quality * (1 + sqrt(max(0, 1 - dot * dot))) : 0
    }
    for j in patches.indices {
      for (i, w) in options[j] {
        gains[i] += patches[j].area * value(w, first[j])
      }
    }
    var order = [Int]()
    var useful = Set<Int>()
    var owner = [Int: Int]()
    var last = earlier.last?.position ?? home
    while order.count < 64 && useful.count < 16 {
      var best = 1e-8
      var winner: Int?
      for i in gains.indices where gains[i] > best {
        let score = gains[i] / (1 + 0.15 * (views[i].position - last).length)
        if score > best {
          best = score
          winner = i
        }
      }
      guard let i = winner else { break }
      gains[i] = -.infinity
      order.append(i)
      last = views[i].position
      for j in views[i].hits where !paired.contains(j) {
        guard let w = witness(last, j), value(w, first[j]) > 0 else { continue }
        let prior = first[j]
        observe(j, w.ray)
        if prior == nil {
          owner[j] = i
        } else {
          if let k = owner[j] { useful.insert(k) }
          useful.insert(i)
        }
        for (k, x) in options[j] {
          let next = paired.contains(j) ? 0 : value(x, first[j])
          gains[k] += patches[j].area * (next - value(x, prior))
        }
      }
    }
    // Once no more geometric pairs are available, require two views
    // at 2.5 mm/px, including incidence. A distant pair does not retire
    // a patch from this second price list.
    if useful.isEmpty && !fine && !surfaceOnly {
      return surfaceViews(views, patches, after: earlier, fine: true, visible: visible)
    }
    return order.filter(useful.contains).map { views[$0] }
  }
}
