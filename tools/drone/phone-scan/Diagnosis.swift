import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSupport

// Attacks use the same public sensor types as the live map.
@Test func phoneCannotClearOutsideLaunch() {
  let world = SimulatedWorld(home: 1, seed: 1)
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  var d = DepthView(
    time: 1, width: 1, height: 1, metres: [3],
    lens: SimulatedWorld.lens, camera: SimulatedWorld.pose(at: [0, 1, 0], yaw: 0),
    relativeError: 0.01)
  d.positionBound = 0.01
  let far = Key(World(0, 1, -2))
  survey.observe(d, spin: true)
  #expect(survey.volume.state(far) != .free)
  #expect(survey.volume.state(Key(World(0, 1, -3))) == .solid)
  d.metres = [0]
  d.clearRanges = ClearRanges(metres: [4], confidence: [1])
  survey.observe(d, spin: true)
  d.camera.position.z += 0.25
  survey.observe(d, spin: true)
  #expect(survey.volume.state(far) != .free)
  // The survey atlas must not acquire independent witnesses from phone frames.
  var wide = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  wide.volume.atlas = SurveyGrid(world.space)
  wide.observe(d, spin: true)
  d.camera.position.x += 0.50
  wide.observe(d, spin: true)
  #expect(wide.volume.atlas?.origins.isEmpty == true)
}

@Test func grazingLiveRaysCannotClearTheCell() {
  let world = SimulatedWorld(home: 1, seed: 1)
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  let far = Key(World(0, 1, -2))
  var d = DepthView(
    time: 1, width: 31, height: 31, metres: Array(repeating: 0, count: 31 * 31),
    lens: SimulatedWorld.lens, camera: SimulatedWorld.pose(at: [0, 1, 0], yaw: 0),
    relativeError: 0.01)
  // A ray touching a corner must not clear the centre of an entire voxel.
  d.metres[31 * 15 + 15] = 3
  d.positionBound = 0.10
  survey.observe(d)
  #expect(survey.volume.state(far) != .free)
  d.time = 2
  d.metres = Array(repeating: 3, count: 31 * 31)
  survey.observe(d)
  #expect(survey.volume.state(far) == .free)
}

// Run with the original Volume to trace the transition that opened each bad cell.
// Replay only uses truth to label the result, never to create the map.
private func trace(_ scan: SpinScan, _ site: Site, _ name: String, _ cm: Int) async throws {
  let w = site.world
  let explorer = DroneExplorer()
  try await explorer.begin(scan: scan, space: w.space, profile: SimulatedWorld.profile, resume: nil)
  let snapshot = await explorer.freeSpace()
  let v = try #require(snapshot as? Volume)
  let r = hypot(0.14, 0.14)
  let h = World(r, 0.06, r) + 0.08
  let p = scan.launch.position
  if v.freeTravel(from: p, along: [0, 1, 0], halfExtents: h, limit: 1.32) < 1.32 {
    let a = Key(p - h)
    let b = Key(p + h + World(0, 1.32, 0))
    var reasons = Set<String>()
    for x in a.x...b.x {
      for z in a.z...b.z {
        for y in a.y...b.y {
          let k = Key(x, y, z)
          if v.open(k, lifting: true) { continue }
          if v.padObstacle.contains(k.column) { reasons.insert("peak") }
          if !v.pad.contains(k.column) { reasons.insert("support") }
          if v.lintels.contains(k.column) { reasons.insert("lintel") }
          if y > Key(World(0, v.padHeight + 0.04, 0)).y {
            reasons.insert(v.state(k) == .solid ? "solid" : "air")
          }
        }
      }
    }
    print("lost", name, w.seed, cm, reasons.sorted().joined(separator: "+"))
  }
  guard cm == 0 else { return }
  var bad = [Key: Int]()
  for (i, box) in w.boxes.enumerated() where i > 0 {
    let a = Key(box.low)
    let b = Key(box.high)
    for col in v.allowed.keys where col.x >= a.x && col.x <= b.x && col.z >= a.z && col.z <= b.z {
      for y in a.y...b.y {
        let k = Key(col.x, y, col.z)
        if v.state(k) == .free && (k.centre - box.low).min() > 0 && (box.high - k.centre).min() > 0
        {
          bad[k] = i
        }
      }
    }
  }
  guard !bad.isEmpty else { return }
  var replay = Survey(volume: Volume(space: w.space, launch: p))
  var proof = [Key: String]()
  for (n, frame) in scan.keyframes.enumerated() {
    let d = frame.depth
    let prior = Set(bad.keys.filter { replay.volume.state($0) != .free })
    replay.observe(d, spin: true)
    let changed = Set(prior.filter { replay.volume.state($0) == .free })
    if changed.isEmpty { continue }
    let o = d.camera.position
    let axis = d.camera.rotate([0, 0, -1])
    let dx = d.camera.rotate([1, 0, 0])
    let dy = d.camera.rotate([0, -1, 0])
    for i in d.metres.indices {
      let u = ((Double(i % d.width) + 0.5) / Double(d.width) - d.lens.cx) / d.lens.fx
      let t = ((Double(i / d.width) + 0.5) / Double(d.height) - d.lens.cy) / d.lens.fy
      let ray = axis + dy * t + dx * u
      let weak = d.metres[i] == 0
      let z = weak ? Double(d.clearRanges?.metres[i] ?? 0) : Double(d.metres[i])
      if !(z > 0) { continue }
      let distance = (ray * z).length
      let end = distance * (1 - 2 * d.relativeError)
      var s = 0.0
      while s < (weak ? min(6, end) - Key.size : end) {
        let k = Key(o + (ray * z) / distance * s)
        if changed.contains(k), replay.volume.weak.contains(k) == weak, let j = bad[k] {
          let box = w.boxes[j]
          let path = box.intersects(from: o, to: o + ray * z) ? "through" : "skirt"
          proof[k] =
            "\(box.finish) \(j) \(weak ? "range" : "depth") \(path) \(n) \(i) \(k.x) \(k.y) \(k.z)"
        }
        s += Key.size * 0.65
      }
    }
  }
  for k in bad.keys.sorted() { print("cause", name, w.seed, proof[k] ?? "untraced") }
}

@Test func diagnoseOriginal() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_DIAGNOSE"] == "1" else { return }
  for name in ["home", "factory", "ranch"] {
    for seed in 1...18 {
      let site = try Site(name, seed: UInt64(seed), layout: seed % 8)
      let input = site.spin()
      for cm in [0, 2, 4] {
        let shifted = try stressed(input, world: site.world, b: Double(cm) / 100)
        try await trace(shifted, site, name, cm)
      }
    }
  }
}

// Feed the unmodified trace from 910c194a7 to the common live/phone proof.
// Check every frame of each old room, independently of shaft confinement.
@Test func originalFailuresFailTheAirborneProof() throws {
  guard let path = ProcessInfo.processInfo.environment["PHONE_TRACE"] else { return }
  let text = try String(contentsOfFile: path, encoding: .utf8)
  var targets = [String: [(Int, Key)]]()
  for line in text.split(separator: "\n") where line.hasPrefix("cause ") {
    let row = line.split(separator: " ")
    try #require(row.count == 12)
    let key = Key(Int32(row[9])!, Int32(row[10])!, Int32(row[11])!)
    targets[String(row[1]) + "-" + String(row[2]), default: []].append((Int(row[7])!, key))
  }
  var total = 0
  var same = 0
  var any = 0
  for id in targets.keys.sorted() {
    let parts = id.split(separator: "-")
    let seed = Int(parts[1])!
    let site = try Site(String(parts[0]), seed: UInt64(seed), layout: seed % 8)
    let scan = try stressed(site.spin(), world: site.world, b: 0)
    let proofs = scan.keyframes.map { CellProof($0.depth, error: 0, ranges: $0.depth.clearRanges) }
    for (i, key) in targets[id]! {
      total += 1
      if proofs[i].covers(key, allowRanges: true) { same += 1 }
      if proofs.contains(where: { $0.covers(key, allowRanges: true) }) { any += 1 }
    }
  }
  print("old cells", total, "same exposure", same, "any exposure", any)
  #expect(total == 275 && same == 0 && any == 0)
}
