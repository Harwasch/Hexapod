import Capture
import DroneKit
import DroneSimulated
import Foundation
import LiveSplat
import Testing

@testable import DroneExplore

private let w = 256, h = 192, f = 1414.0 * 256 / 1920
private let count = w * h
private let origin = 10.0
private let launch = Pose(position: [0, 0.06, 0], rotation: [0, 0, 0, 1])
private let profile = SimulatedWorld.profile

// A fixed room shell outside the test cell. Omit the fixture itself from the shell.
private func room() -> ScanMesh {
  var out = ScanMesh()
  for axis in 0..<3 {
    for side in [-1, 1] {
      let base = UInt32(out.vertices.count)
      for i in 0..<4 {
        var p = SIMD3<Float>.zero
        p[axis] = Float(side)
        p[(axis + 1) % 3] = i & 1 == 0 ? -1 : 1
        p[(axis + 2) % 3] = i & 2 == 0 ? -1 : 1
        out.vertices.append(p * [3, 1.5, 3] + [0, 1.5, 0])
      }
      for t: SIMD3<UInt32> in [[0, 1, 2], [2, 1, 3]] {
        out.faces.append(.init(t &+ base, classification: 0))
      }
    }
  }
  return out
}

private func frame(_ index: Int, _ eye: World) -> CaptureFrame {
  let yaw = [-6.0, 1, 16][index] * .pi / 180
  let c = cos(yaw), s = sin(yaw)
  return CaptureFrame(
    index: index, timestamp: 0.4 * Double(index),
    transform: [c, 0, s, eye.x, 0, 1, 0, eye.y, -s, 0, c, eye.z, 0, 0, 0, 1],
    intrinsics: [f, 0, 128, 0, f, 96, 0, 0, 1], imageWidth: w, imageHeight: h,
    trackingState: "normal",
    depth: .init(file: "frame.f32z", confidence: "mask.u8z", width: w, height: h))
}

private func append(
  _ frame: CaptureFrame, _ luma: [UInt8], _ z: [Float], _ mask: [UInt8], to spin: inout SpinCapture
) throws {
  let depth = try z.withUnsafeBytes {
    try DepthCodec.depth.encode($0, width: w, height: h, rowBytes: w * 4)
  }
  let confidence = try mask.withUnsafeBytes {
    try DepthCodec.confidence.encode($0, width: w, height: h, rowBytes: w)
  }
  try spin.append(frame, luma: luma, depth: depth, mask: confidence, relativeError: 0.02)
}

private func start(_ spin: SpinCapture, _ mesh: ScanMesh) async throws -> DroneExplorer {
  let room = try spin.prepare(mesh: ScanMesh(data: mesh.encoded()))
  let explorer = DroneExplorer()
  try await explorer.begin(scan: room.scan(launch: launch), space: room.space, profile: profile, resume: nil)
  return explorer
}

private func state(_ explorer: DroneExplorer, _ target: World) async throws -> Volume.State {
  let space = await explorer.freeSpace()
  return try #require(space as? Volume).state(Key(target))
}

// The ray misses the 35 mm pole by 37.5 mm but shares its 16 cm cell.
// No occupied endpoint in that cell. Neither viewpoint nor bearing changes.
private func pass(_ explorer: DroneExplorer, _ target: World) async throws -> String {
  var trace = ""
  for n in 0...3 {
    if n > 0 {
      var depth = DepthView(
        time: 12 + Double(n) / 3, width: 1, height: 1, metres: [2.14],
        lens: .init(fx: 1, fy: 1, cx: 0.5, cy: 0.5, calibrated: true),
        camera: .init(position: target + [0.055, 0, 1.5], rotation: launch.rotation),
        relativeError: 0.02)
      depth.positionBound = 0.01
      await explorer.observe(depth)
    }
    switch try await state(explorer, target) {
    case .solid: trace += "S"
    case .free: trace += "F"
    case .unknown: trace += "?"
    }
  }
  return trace
}

@Test func thinControl() async throws {
  var spin = SpinCapture(origin: origin)
  var input = frame(1, [0.08, 1.2, -0.52])
  let luma = [UInt8](repeating: 210, count: count)
  let z = [Float](repeating: 1, count: count)
  let good = [UInt8](repeating: 2, count: count)
  let target = World(0.08, 1.2, -1.52)
  let ref = input.depth
  input.depth = nil
  #expect(throws: CaptureError.invalidFrame) {
    try append(input, luma, z, good, to: &spin)
  }
  input.depth = ref
  #expect(throws: CaptureError.invalidFrame) {
    try append(input, luma, z, [UInt8](repeating: 0, count: count), to: &spin)
  }
  try append(input, luma, z, good, to: &spin)
  let view = try #require(spin.frames.first?.depth)
  #expect(view.positionBound == nil)
  let bare = try await start(spin, room())
  let unstamped = try await state(bare, target)
  #expect(unstamped == .unknown)
  var stamped = view
  stamped.positionBound = 0.01
  await bare.observe(stamped)
  let observed = try await state(bare, target)
  #expect(observed == .solid)
  var mesh = room()
  mesh.vertices.append(SIMD3<Float>(target))
  let history = try await pass(start(spin, mesh), target)
  #expect(history == "SSSF")
  print("No depth rejected. Depth only:", unstamped, "stamped control:", observed, "mesh:", history)
}

// Little-endian local stream written by camera.cpp. Decode one trial at a time.
private enum FixtureError: Error { case short, badRecord }

private func take<T>(_ type: T.Type, _ n: Int, _ file: FileHandle) throws -> [T] {
  let size = n * MemoryLayout<T>.stride
  let data = try file.read(upToCount: size) ?? Data()
  guard data.count == size else { throw FixtureError.short }
  return data.withUnsafeBytes { raw in
    (0..<n).map { raw.loadUnaligned(fromByteOffset: $0 * MemoryLayout<T>.stride, as: T.self) }
  }
}

private func readTrial(_ stream: FileHandle) async throws -> String {
  let row = try take(Double.self, 13, stream)
  let d = row[1], height = row[0] == 1 ? 0.4 : 1.2
  let target = World(0.08, height, -1.52)
  var mesh = room(), proxy = AreaMesh()
  var spin = SpinCapture(origin: origin)
  var measured = false
  for n in 0..<3 {
    let luma = try take(UInt8.self, count, stream)
    let z = try take(Float.self, count, stream)
    let mask = try take(UInt8.self, count, stream)
    let error = Double((Int(row[2]) + n) % 5 - 2) * 0.0004
    let eye = target + World(Double(n - 1) * 0.08 + row[5] + error, -row[6], d)
    var input = frame(n, eye)
    let ref = input.depth
    input.depth = nil
    do {
      try spin.append(input, luma: luma, depth: Data(), mask: Data(), relativeError: 0.02)
      throw FixtureError.badRecord
    } catch CaptureError.invalidFrame {}
    input.depth = ref
    try append(input, luma, z, mask, to: &spin)
    let view = spin.frames[n].depth
    guard view.positionBound == nil else { throw FixtureError.badRecord }
    for i in view.metres.indices where view.metres[i].isFinite {
      if let p = view.sample(i), Key(p) == Key(target) {
        measured = true
        break
      }
    }
    // Explicit stand-in for opaque Apple reconstruction. No object vertices
    // are inserted by the fixture. Only the production preview triangulator
    // can add something to the room shell in these trials.
    proxy.add(frame: input, width: w, height: h, values: view.metres, confidence: mask)
  }
  mesh.append(proxy.mesh)
  let explorer = try await start(spin, mesh)
  let trace: String
  if row[0] < 4 {
    trace = try await pass(explorer, target)
  } else {
    trace = try await state(explorer, target) == .solid ? "S" : "?"
  }
  let cells = row.map { String($0) } + [measured ? "1" : "0", trace]
  return cells.joined(separator: ",") + "\n"
}

@Test func thinMatrix() async throws {
  let env = ProcessInfo.processInfo.environment
  guard let records = env["RECORDS"], let out = env["THIN"] else { return }
  var results = "item,distance,phase,shade,side,dx,dy,profile,published,stereo,point,spot,wide,depth,trace\n"
  for id in [1, 2, 4, 6] {
    let file = try FileHandle(forReadingFrom: URL(fileURLWithPath: records + "/range\(id)"))
    defer { try? file.close() }
    let end = try file.seekToEnd()
    try file.seek(toOffset: 0)
    while try file.offset() < end { results += try await readTrial(file) }
  }
  try results.write(toFile: out + "/trials.csv", atomically: true, encoding: .utf8)
}
