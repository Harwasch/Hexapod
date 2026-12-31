import Capture
import Foundation
import LiveSplat

/// Synthetic sensor frames at the worker's 12 Hz ceiling. Reprojection uses the
/// preceding 60 Hz camera pose, as on the phone, not the preceding worker pose.
enum TintScene: String, CaseIterable {
  case walk, turn, small, far, beyond

  var seconds: Int {
    switch self {
    case .walk: 8
    case .turn, .small: 16
    case .far, .beyond: 2
    }
  }

  func pose(_ time: Double) -> ScanDepth {
    let yaw = self == .small || self == .turn ? Float(time * .pi / 8) : 0
    let right = V(cos(yaw), 0, -sin(yaw)), back = V(sin(yaw), 0, cos(yaw))
    let origin: V
    switch self {
    case .walk: origin = [Float((time - 4) * 0.4), Float(1.4 + 0.04 * sin(time * 5)), 0]
    case .turn: origin = .zero
    case .small: origin = -back * 0.10
    case .far, .beyond: origin = [Float((time - 1) * 0.3), 0, 0]
    }
    return ScanDepth(x: right, y: [0,1,0], z: back, origin: origin, time: time,
      focal: [1440,1440], principal: [960,720], imageSize: [1920,1440], shutter: 1.0 / 250)
  }

  func depth(_ view: ScanDepth, dx: Float, dy: Float) -> Float {
    let p = view.origin
    switch self {
    case .walk:
      return roomDepth(x: Double(p.x), y: Double(p.y), dx: Double(dx), dy: Double(dy))
    case .turn, .small:
      // The same 2.5 m square room, either a fixed pivot or a short circular shuffle.
      let ray = view.x * dx - view.z
      return min(((ray.x < 0 ? -1.25 : 1.25) - p.x) / ray.x,
        ((ray.z < 0 ? -1.25 : 1.25) - p.z) / ray.z, 1.25 / abs(dy))
    case .far, .beyond:
      // Keep the whole panel inside the 4.5 m sphere, then repeat wholly outside.
      let d: Float = self == .far ? 4.25 : 4.75
      return abs(p.x + dx * d) <= 0.9 && abs(dy * d) <= 0.7 ? d : 0
    }
  }
}

struct TintResult {
  let seen, before, after, free, lean, oldUploads, rawUploads, uploads: Int
  let seconds80: Double?
  let oldMS, ms: Double

  var summary: String {
    func share(_ n: Int, _ total: Int) -> String {
      total == 0 ? "—" : String(format: "%.2f%%", 100 * Double(n) / Double(total))
    }
    let delay = seconds80.map { String(format: "%.2fs", $0) } ?? "—"
    return "\(seen) cells, colour \(share(before, seen)) → \(share(after, seen)), " +
      "free \(share(free, after)) (step \(share(free - lean, after)), lean \(share(lean, after))), " +
      "80% \(delay), publications \(oldUploads) → \(uploads) (unbatched \(rawUploads)), " +
      String(format: "CPU %.3f → %.3f ms/frame", oldMS, ms)
  }
}

func replayTint(_ scene: TintScene, width: Int = 256, prior: Int = 0) throws -> TintResult {
  var old = FrozenCoverage(), live = ScanCoverage()
  // Seed distinct, already coloured cells outside this walk. Exclude setup,
  // rendering the depth planes and checking parity from both CPU measurements.
  for j in 0...3 {
    for i in 0..<prior {
      let p = V(Float(i % 500) + 10, Float(i / 500), 0)
      let t = Double(j - 4) / 8
      old.observe(point: p, normal: [0,0,1], camera: p + [0,0,1], time: t, blurPixels: 0)
      live.observe(point: p, normal: [0,0,1], camera: p + [0,0,1], time: t, blurPixels: 0)
    }
  }
  _ = live.publish(at: -0.125) { _ in true }
  let height = width * 3 / 4, frames = scene.seconds * 12 + 1
  let focal = Float(width) * 0.75
  var oldTicks: clock_t = 0, ticks: clock_t = 0
  var oldUploads = 0, rawUploads = 0, uploads = 0
  var progress: [(time: Double, free: Int)] = []
  var points: [V] = []
  for i in 0..<frames {
    let t = Double(i) / 12, view = scene.pose(t)
    let previous = i == 0 ? nil : scene.pose(t - 1.0 / 60)
    var depth = [Float](repeating: 0, count: width * height)
    for y in 0..<height {
      for x in 0..<width {
        depth[y * width + x] = scene.depth(view, dx: (Float(x - width / 2) + 0.5) / focal,
          dy: (Float(height / 2 - y) - 0.5) / focal)
      }
    }
    func sample(_ visit: (V, V, Float, Bool) -> Void) {
      view.samples(width: width, height: height, previous: previous, depth: { depth[$1 * width + $0] },
        confidence: { x, _ in x < width / 40 ? 0 : 2 }, visit: visit)
    }
    let before = old.clearedCount, revision = live.revision
    func baseline() {
      let start = clock()
      sample { p, n, blur, interior in
        old.observe(point: p, normal: n, camera: view.origin, time: t, blurPixels: blur, interior: interior)
      }
      oldTicks += clock() - start
    }
    func current() {
      let start = clock()
      sample { p, n, blur, interior in
        live.observe(point: p, normal: n, camera: view.origin, time: t, blurPixels: blur, interior: interior)
      }
      ticks += clock() - start
    }
    // Alternate which version reads the depth plane first.
    if i.isMultiple(of: 2) { baseline(); current() } else { current(); baseline() }
    if old.clearedCount != before { oldUploads += 1 }
    if live.revision != revision { rawUploads += 1 }
    if let free = live.publish(at: t, { $0.tintClearedCount }) {
      uploads += 1
      progress.append((t, free))
    }

    if prior == 0 && old.clearedCount != before {
      points = old.slots.compactMap { slot in
        guard slot.w != 0 else { return nil }
        return (V(Float(slot.x), Float(slot.y), Float(slot.z)) + 0.5) * FrozenCoverage.cellMetres
      }
    }
    guard old.seenCount == live.seenCount, old.clearedCount == live.clearedCount,
      old.fraction == live.fraction,
      points.allSatisfy({ old.opacity(at: $0, time: t) == live.opacity(at: $0, time: t) })
    else { throw CaptureError.invalidFrame }
  }
  let coloured = live.clearedCount - prior
  let first = progress.first { coloured > 0 && $0.free * 5 >= coloured * 4 }
  let ms = 1000 / (Double(CLOCKS_PER_SEC) * Double(frames))
  return TintResult(seen: live.seenCount - prior, before: old.clearedCount - prior, after: coloured,
    free: live.tintClearedCount, lean: live.leanCount, oldUploads: oldUploads, rawUploads: rawUploads, uploads: uploads,
    seconds80: first.map { $0.time + Double(CoverageAppearance.fadeSeconds) },
    oldMS: Double(oldTicks) * ms, ms: Double(ticks) * ms)
}

func reportTint() throws {
  for scene in TintScene.allCases {
    let result = try replayTint(scene)
    print(scene.rawValue, result.summary)
    if scene == .walk {
      let long = try replayTint(.walk, prior: 200_000 - result.seen)
      print("walk ending at 200k", long.summary)
    }
  }
}
