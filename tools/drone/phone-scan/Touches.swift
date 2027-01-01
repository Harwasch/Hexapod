import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSimulated

#if !FROZEN
  @testable import DroneSupport
#endif

private typealias XYZ = SIMD3<Double>
private struct Recorded: Decodable {
  struct Cam: Decodable {
    let rotation: SIMD4<Double>
    let position: XYZ
  }
  let time, bound, relative: Double
  let width, height: Int
  let metres, hints: [Float]
  let camera: Cam
  func view() -> DepthView {
    var v = DepthView(
      time: time, width: width, height: height, metres: metres, lens: SimulatedWorld.lens,
      camera: Pose(position: camera.position, rotation: camera.rotation), relativeError: relative)
    v.positionBound = bound
    #if FROZEN
      v.possibleObstacles = hints
    #else
      for i in hints.indices where hints[i] > 0 && hints[i] <= 2.5 {
        let u = ((Double(i % width) + 0.5) / Double(width) - v.lens.cx) / v.lens.fx
        let t = (v.lens.cy - (Double(i / width) + 0.5) / Double(height)) / v.lens.fy
        v.warnings.append(XYZ(u, t, -1) * Double(hints[i]))
      }
    #endif
    return v
  }
}

private struct Touch: Codable {
  let object: Int
  let origin: XYZ
}

private func lattice(_ b: SimBox, _ i: Int, _ probe: (Touch) -> Void) {
  for x in stride(from: b.low.x - 0.18, through: b.high.x + 0.18, by: 0.04) {
    for y in stride(from: max(0.25, b.low.y - 0.05), through: min(2.5, b.high.y + 0.05), by: 0.04) {
      for z in stride(from: b.low.z - 0.18, through: b.high.z + 0.18, by: 0.04) {
        let q = XYZ(x, y, z)
        if b.distance(from: q, halfExtents: [0.14, 0.06, 0.14]) == 0 {
          probe(Touch(object: i, origin: q))
        }
      }
    }
  }
}

private func recordedWorld(_ folder: URL) throws -> SimulatedWorld {
  let boxes = try JSONDecoder().decode(
    [[XYZ]].self, from: Data(contentsOf: folder.appendingPathComponent("boxes.json")))
  for h in 0..<8 {
    for s in 0...60 {
      let w = SimulatedWorld(home: h, seed: UInt64(s))
      if w.boxes.count == boxes.count
        && zip(w.boxes, boxes).allSatisfy({ b, p in
          (b.low - p[0]).magnitudeSquared < 1e-12 && (b.high - p[1]).magnitudeSquared < 1e-12
        })
      {
        return w
      }
    }
  }
  throw NSError(domain: "Unknown recording " + folder.lastPathComponent, code: 1)
}

extension SIMD3 where Scalar == Double {
  fileprivate var magnitudeSquared: Double { (self * self).sum() }
}

@Test func fixedTouches() throws {
  let env = ProcessInfo.processInfo.environment
  guard let path = env["PHONE_TOUCH"], let output = env["PHONE_ORIGINS"] else { return }
  let frozen = URL(fileURLWithPath: output)
  var count = 0
  let folders = (33...40).map { "fl/home-\($0)" } + (1...8).map { "fl2/homes-\($0)" }
  for name in folders {
    let folder = URL(fileURLWithPath: path).appendingPathComponent(name)
    let world = try recordedWorld(folder)
    let path = frozen.appendingPathComponent(folder.lastPathComponent + ".json")
    let frames = try String(
      contentsOf: folder.appendingPathComponent("worker.log"), encoding: .utf8
    ).split(separator: "\n").filter { $0.hasPrefix("depth ") }.map {
      try JSONDecoder().decode(Recorded.self, from: Data($0.dropFirst(6).utf8)).view()
    }
    try #require(!frames.isEmpty)
    #if FROZEN
      // The historical attack first selected only colliding origins whose centre
      // was free in 165ab6ec4. Freeze that predicate exactly once across modes.
      var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
      let scan = world.spinScan(rgb: false)
      for f in scan.keyframes { survey.observe(f.depth, spin: true) }
      try survey.volume.mesh(scan)
      for v in frames { survey.observe(v) }
      var original = [Touch]()
      for (i, b) in world.boxes.enumerated() where i > 0 {
        lattice(b, i) { t in if survey.volume.state(Key(t.origin)) == .free { original.append(t) } }
      }
      try JSONEncoder().encode(original).write(to: path)
      let baseline = original.filter {
        survey.volume.freeTravel(
          from: $0.origin, along: [0, 1, 0], halfExtents: XYZ(0.198, 0.06, 0.198) + 0.08,
          limit: 0.001) == 0.001
      }
      print("frozen", name, original.count, baseline.count)
      #expect(baseline.isEmpty)
    #else
      let original = try JSONDecoder().decode([Touch].self, from: Data(contentsOf: path))
      try replay(world, folder, original, frames)
    #endif
    count += original.count
  }
  #expect(count == 344316)
}

#if !FROZEN
  private func replay(
    _ world: SimulatedWorld, _ folder: URL, _ original: [Touch], _ live: [DepthView]
  ) throws {
    struct Tick: Decodable { let truth: XYZ }
    let route = try String(
      contentsOf: folder.appendingPathComponent("ticks.jsonl"), encoding: .utf8
    ).split(separator: "\n").map {
      try JSONDecoder().decode(Tick.self, from: Data($0.utf8)).truth
    }.filter { $0.y > 0.35 }
    let name = folder.lastPathComponent
    var attacked = world
    var more = [Touch]()
    var labels = world.boxes.enumerated().map { "\($0.offset)-\($0.element.finish)" }
    try #require(!route.isEmpty)
    for (i, kind) in ["leg", "cord", "glass"].enumerated() {
      let spot = route[(i + 1) * route.count / 4]
      for beside in [false, true] {
        let centre = spot + XYZ(beside ? 0.18 : 0, 0, 0)
        let w = [0.0175, 0.004, 0.005][i]
        let h = XYZ(w, 0.45, i == 2 ? 0.27 : w)
        let b = SimBox(centre - h, centre + h, i == 2 ? .glass : .blank, 0xe9dfce)
        lattice(b, attacked.boxes.count) { more.append($0) }
        labels.append(kind + (beside ? "-beside" : "-on"))
        attacked.boxes.append(b)
      }
    }
    for injected in [false, true] {
      let w = injected ? attacked : world
      // The aircraft replay is deliberately blind to new objects. The
      // opening sensor may only veto. Keep all historical queries even
      // if the current map has no free origin at all.
      let site = try Site("fixture", fixture: w)
      let raw = site.padWalk()
      for mode in ["lidar", "pictures", "none"] {
        var survey = Survey(volume: Volume(space: w.space, launch: w.launch.position))
        if mode != "none" {
          let scan = try site.finishWalk(raw, pictures: mode == "pictures")
          for f in scan.keyframes { survey.volume.warn(f.depth) }
          try survey.volume.mesh(scan)
        }
        for v in live { survey.observe(v) }
        let probes = injected ? more : original
        var allowed = [Int](repeating: 0, count: 4)
        var free = 0
        for t in probes {
          if survey.volume.state(Key(t.origin)) == .free { free += 1 }
          for (i, cm) in [8, 16, 20, 24].enumerated() {
            let h = XYZ(0.198, 0.06, 0.198) + Double(cm) / 100
            if survey.volume.freeTravel(
              from: t.origin, along: [0, 1, 0], halfExtents: h, limit: 0.001) == 0.001
            {
              allowed[i] += 1
              print("ALLOWED", name, mode, cm, labels[t.object], t.origin)
            }
          }
        }
        print("touch", name, mode, injected, probes.count, free, allowed)
        #expect(allowed == [0, 0, 0, 0])
      }
    }
  }
#endif
