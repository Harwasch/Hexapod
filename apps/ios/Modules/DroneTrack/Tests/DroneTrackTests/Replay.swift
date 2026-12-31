import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

private struct Exposure: Decodable {
  struct Receipt: Decodable {
    let time: Double
    let lock: Bool
  }
  let direct: Receipt
  let n: Int
  let time: Double
  let fix: Receipt?
  let readings: String?
  let rawTelemetry: Telemetry
  let telemetry: Telemetry?
  let body: Pose
  let pitchStep: Double
  let flight: String
  let pivot: Bool
}

private func trace(
  _ tracker: isolated DroneTracker, _ name: String, _ raw: Bool, _ input: String, _ output: String
) throws {
  let world: SimulatedWorld
  if name == "home" {
    world = SimulatedWorld(home: 1, seed: 2)
  } else {
    let factory = SimulatedWorld(site: .factory, seed: 2)
    world = name == "factory" ? try factory.launching(at: [2, -5]) : factory
  }
  var scan = ninthSpin(world)
  scan.keyframes.removeAll { $0.depth.positionBound == 0.06 }
  try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
  let variant = raw ? "raw" : "decoded"
  let path = input + "/" + name
  let bytes = try Data(
    contentsOf: URL(fileURLWithPath: path + "/" + variant + ".gray"), options: .mappedIfSafe)
  let lines = try String(contentsOfFile: path + ".jsonl", encoding: .utf8).split(separator: "\n")
  let size = 480 * 270
  let optics = ProcessInfo.processInfo.environment["OPTICS"] != nil
  try #require(
    bytes.count == size * lines.count
      && lines.count == (name == "home" ? (optics ? 836 : 1675) : 100))
  var csv =
    "n,t,lock,state,error,sigma,bound,ms,cpu,depth,anchored,confidence,reason,points,relative\n"
  let decoder = JSONDecoder()
  var audit = BridgeAudit()
  var delivered = 0
  var locks = 0
  var fast = 0
  var slow = 0
  var fastLost = 0
  var slowLost = 0
  var pivots = 0
  var miss = 0
  var worst = 0.0
  var readings = AircraftReadings(world: world)
  for (i, line) in lines.enumerated() {
    let s = try decoder.decode(Exposure.self, from: Data(line.utf8))
    try #require(i == s.n)
    guard let time = raw ? s.time : s.fix?.time else { continue }
    let frame = CameraFrame(
      time: time, width: 480, height: 270, luma: Array(bytes[i * size..<(i + 1) * size]),
      lens: SimulatedWorld.lens)
    let cpu = cpuTime()
    let start = DispatchTime.now().uptimeNanoseconds
    let packet = raw ? s.rawTelemetry : s.telemetry
    let current = (s.readings ?? "perfect-readings") == readings.mode.rawValue
    let info = current ? packet : packet.map { readings.sample($0) }
    let p = tracker.track(frame, telemetry: info)
    let map = tracker.takeDepth()
    let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
    let duration = cpuTime() - cpu
    if !optics {
      audit.observe(
        i, frame, info, p, s.body.position, map,
        original: raw ? s.direct.lock : s.fix?.lock)
    }
    delivered += 1
    let locked = p.usableLock
    let e = distance((p.body?.position ?? XYZ(repeating: .nan)) - s.body.position)
    let bound = p.positionBound(age: 0)
    if locked {
      locks += 1
      worst = max(worst, e / bound)
      #expect(e <= bound, "\(name) \(variant) frame \(i)")
    }
    if s.flight == "flying" {
      if s.pitchStep >= 3 {
        fast += 1
        if !locked { fastLost += 1 }
      } else {
        slow += 1
        if !locked { slowLost += 1 }
      }
      if s.pivot {
        pivots += 1
        if !locked { miss += 1 }
      }
    }
    let count = map?.metres.filter { $0 > 0 }.count ?? 0
    let reason = locked ? Int(tracker.mapStats?.depthReason ?? 0) : 0
    csv +=
      "\(i),\(time),\(locked ? 1:0),\(p.state.rawValue),\(e),\(p.error),\(bound),\(ms),\(duration),\(map == nil ? 0:1),\(tracker.mapStats?.anchored ?? 0),\(p.confidence),\(reason),\(count),\(map?.relativeError ?? 0)\n"
  }
  if name == "home" && !optics {
    #expect(miss * 100 <= 2 * lines.count)
    #expect(fastLost * 100 <= 2 * fast)
    #expect(locks * 100 >= 95 * lines.count)
  }
  try csv.write(
    toFile: output + "/" + name + "-" + variant + ".csv", atomically: true, encoding: .utf8)
  print(
    name, variant, "start", tracker.startCheck, scan.keyframes.count, "locks", locks, delivered,
    "lost fast", fastLost, fast, "slow", slowLost, slow, "pivot", miss, pivots, "worst", worst)
  try audit.write(output + "/" + name + "-" + variant)
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["TRACE_OUT"] != nil))
func flightRecording() async throws {
  let env = ProcessInfo.processInfo.environment
  let input = try #require(env["TRACE_IN"])
  let output = try #require(env["TRACE_OUT"])
  for site in (env["OPTICS"] == nil ? ["factory", "factory-centre", "home"] : ["home"]) {
    for raw in [true, false] {
      try await trace(DroneTracker(), site, raw, input, output)
    }
  }
}
