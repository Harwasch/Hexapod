// Offline diagnostic only. No guard, map, flight commands or pose feedback.
import DroneKit
import DroneSimulated
import DroneTrack
import Foundation

private struct PositionFrame: Encodable {
  let warning = PositionNotice.warning
  let n, keys: Int
  let submitted, lock: Bool
  let start: String
  let error, bound: Double?
  let overlap: Double
  let grounded: Bool
  let stamp: Double?
  let packetGap: Double?
}

// Same 64×36 surface witness convention as real/diagnosis.py, using the
// simulator's original phone depth samples rather than tracker features.
// Keep this reference separate from perturbed measurements and stated errors.
private struct Witness {
  let depth: DepthView
  let right, down, ahead: P
  init(_ key: SpinScan.Keyframe) {
    depth = key.depth
    right = depth.camera.rotate([1, 0, 0])
    down = depth.camera.rotate([0, -1, 0])
    ahead = depth.camera.rotate([0, 0, -1])
  }

  func contains(_ point: P, _ ray: P) -> Bool {
    let v = point - depth.camera.position
    let z = (v * ahead).sum()
    guard z > 0.7, (ray * v).sum() >= 0.8660254037844386 * v.norm else { return false }
    let x = (depth.lens.cx + depth.lens.fx * (v * right).sum() / z) * Double(depth.width)
    let y = (depth.lens.cy + depth.lens.fy * (v * down).sum() / z) * Double(depth.height)
    guard x >= 0, y >= 0, x < Double(depth.width), y < Double(depth.height) else { return false }
    let measured = Double(depth.metres[Int(y) * depth.width + Int(x)])
    return abs(z - measured) <= 0.05 * measured
  }

  static func share(_ image: DepthView, _ keys: [Witness]) -> Double {
    let pose = image.camera, lens = image.lens
    let nearby = keys.filter { ($0.depth.camera.position - pose.position).norm <= 4 }
    var hits = 0
    for y in 0..<36 {
      for x in 0..<64 {
        let i = Int((Double(x) + 0.5) * Double(image.width) / 64)
        let j = Int((Double(y) + 0.5) * Double(image.height) / 36)
        let z = Double(image.metres[j * image.width + i])
        if z <= 0 { continue }
        let u = ((Double(i) + 0.5) / Double(image.width) - lens.cx) / lens.fx
        let v = ((Double(j) + 0.5) / Double(image.height) - lens.cy) / lens.fy
        let ray = pose.rotate([u, -v, -1])
        let p = pose.position + z * ray
        let direction = ray / ray.norm
        if nearby.contains(where: { $0.contains(p, direction) }) { hits += 1 }
      }
    }
    return Double(hits) / (64 * 36)
  }
}

private func adjustScan(_ scan: inout SpinScan, _ choices: Set<String>) {
  for k in scan.keyframes.indices {
    var depth = scan.keyframes[k].depth
    if choices.contains("drift") { depth.camera.position.x += 0.003 * depth.time }
    if choices.contains("scale") { depth.metres = depth.metres.map { $0 * 1.04 } }
    if choices.contains("bound") { depth.positionBound = 0.06 }
    if choices.contains("sigma") { depth.relativeError = 0.04 }
    if choices.contains("noise") {
      var seed = UInt64(k + 2)
      for i in depth.metres.indices {
        seed = seed &* 6364136223846793005 &+ 1
        let uniform = Float(seed >> 40) / 16777216
        depth.metres[i] *= 1 + 0.04 * (2 * uniform - 1)
      }
    }
    if choices.contains("holes") {
      for i in depth.metres.indices where (i * 7919 + k * 421) % 10 < 7 {
        depth.metres[i] = 0
      }
    }
    scan.keyframes[k].depth = depth
  }
}

// Residual radial distortion after rectification. Pull RGB toward centre
// with bilinear sampling. No altered coordinates reach the tracker.
private func distort(_ frame: inout CameraFrame, nominal f: Lens, coefficient: Double) {
  guard let original = frame.rgb else { return }
  var rgb = original
  let w = frame.width, h = frame.height
  let cx = f.cx * Double(w) - 0.5, cy = f.cy * Double(h) - 0.5
  for j in 0..<h {
    for i in 0..<w {
      let dx = Double(i) - cx, dy = Double(j) - cy
      let u = dx / (f.fx * Double(w)), v = dy / (f.fy * Double(h))
      let factor = 1 / (1 + coefficient * (u * u + v * v))
      let x = cx + dx * factor, y = cy + dy * factor
      let a = Int(x), b = Int(y), s = x - Double(a), t = y - Double(b)
      for c in 0..<3 {
        let index = (b * w + a) * 3 + c
        func sample(_ offset: Int) -> Double {
          let one = Double(original[index + offset])
          let two = Double(original[index + offset + 3])
          return one + s * (two - one)
        }
        rgb[(j * w + i) * 3 + c] = UInt8(((1 - t) * sample(0) + t * sample(w * 3)).rounded())
      }
    }
  }
  frame.rgb = rgb
}

func positionCheck(_ site: Site, tracker: isolated DroneTracker = DroneTracker()) throws {
  let args = CommandLine.arguments
  let choices = Set(args[4].split(separator: "+").map(String.init))
  let world = site.world
  var scan = site.spin().padSpin
  if choices.contains("angles") {
    scan.keyframes.removeAll { $0.depth.camera.rotate([0, 0, -1]).z > -0.69 }
  }
  if choices.contains("height") {
    // Six added phone views while lowering to the pad, always last.
    scan.keyframes.removeLast(6)
  }
  let witness = scan.keyframes.map(Witness.init)
  adjustScan(&scan, choices)
  var profile = SimulatedWorld.profile
  if choices.contains("physical") { profile.simulated = false }
  var refused = false
  do { try tracker.begin(scan: scan, profile: profile) }
  catch DroneFailure.refused { refused = true }
  let start = tracker.startCheck.reason
  let source = try String(contentsOfFile: args[3], encoding: .utf8)
  let rows = try source.split(separator: "\n").map {
    try JSONDecoder().decode(PathSample.self, from: Data($0.utf8))
  }
  let codec = try Codec("-", args[5], args[6])
  var sensor = try VirtualCamera(seed: world.seed)
  var lens = profile.lens
  if choices.contains("focal") { lens.fx *= 1.03; lens.fy *= 1.03 }
  if choices.contains("centre") { lens.cx += 8.0 / 480 }
  var coefficient = choices.contains("distortion") ? 0.08 : 0
  if let raw = ProcessInfo.processInfo.environment["POSITION_LENS"] {
    let p = try JSONDecoder().decode([Double].self, from: Data(raw.utf8))
    guard p.count == 4, p[3] >= 0 else { throw DroneFailure.refused("Bad lens stress") }
    lens.fx *= p[0]
    lens.fy *= p[0]
    lens.cx += p[1] / 480
    lens.cy += p[2] / 270
    coefficient = p[3]
  }
  for (i, r) in rows.enumerated() {
    guard r.n == i, r.validMode, abs(r.time - (Double(i) * 0.1 + 0.25)) < 1e-7 else {
      throw DroneFailure.refused("Invalid position replay")
    }
    var image = world.render(camera: r.camera, lens: lens, time: r.time)
    if coefficient > 0 { distort(&image.picture, nominal: profile.lens, coefficient: coefficient) }
    if choices.contains("light"), (i / 10) % 2 == 1, var rgb = image.picture.rgb {
      for j in rgb.indices { rgb[j] /= 2 }
      image.picture.rgb = rgb
    }
    let shot = try sensor.expose(image, outdoor: world.wind != .zero).0
    guard var delivered = try codec.roundtrip(shot).1 else { throw DroneFailure.notConnected }
    delivered.lens = profile.lens
    let receipt = try r.receiptTime()
    let packet = choices.contains("telemetry") ? (i >= 2 ? rows[i - 2].telemetry : nil) : r.telemetry
    var estimate: PoseEstimate?
    if let receipt, !refused {
      delivered.time = receipt + (choices.contains("delay") ? 0.12 : 0)
      estimate = tracker.track(delivered, telemetry: packet)
      _ = tracker.takeDepth()
    }
    let lock = estimate?.usableLock == true
    let result = PositionFrame(n: i, keys: scan.keyframes.count, submitted: receipt != nil,
      lock: lock, start: refused ? "scan-refused" : start,
      error: estimate?.body.map { ($0.position - r.body.position).norm },
      bound: lock ? estimate?.positionBound(age: 0) : nil,
      overlap: Witness.share(image.depth, witness), grounded: packet?.flight == .grounded,
      stamp: estimate == nil ? nil : delivered.time, packetGap: packet.map { abs(delivered.time - $0.receivedAt) })
    try emit(result)
  }
  try codec.finish()
}
