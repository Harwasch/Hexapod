import DroneKit
import DroneSimulated
import Foundation

typealias XYZ = SIMD3<Double>

// Fixed inputs from Benchmarks/record.sh. Only the renderer and scorer
// receive these poses. Never pass an exposure pose to DroneTracker.
struct Sample {
  struct Exposure {
    let time: Double
    let world: SimulatedWorld
    let body, camera: Pose
    let velocity: XYZ
  }
  let time: Double
  let video: Exposure
  let telemetry: Telemetry
  let returning: Bool
}

func sortie(_ world: SimulatedWorld, seconds: Double, offset: Double) throws -> [Sample] {
  let directory =
    ProcessInfo.processInfo.environment["TRACK_PATHS"]
    ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
      ".cache/drone-scan/out/c/replay/path"
    ).path
  let bytes = try Data(contentsOf: URL(fileURLWithPath: directory + "/\(world.home).f64"))
  guard bytes.count.isMultiple(of: 200), (200...2_200_000).contains(bytes.count) else {
    throw DroneFailure.refused("Incomplete flight")
  }
  let data = bytes.withUnsafeBytes { buffer in
    stride(from: 0, to: buffer.count, by: 8).map {
      buffer.loadUnaligned(fromByteOffset: $0, as: Double.self)
    }
  }
  guard data.allSatisfy({ abs($0) < 10000 }) else { throw DroneFailure.refused("Invalid sample") }
  var readings = AircraftReadings(world: world)
  let frames = stride(from: 0, to: data.count, by: 25).map { i -> Sample in
    func triple(_ n: Int) -> XYZ { XYZ(data[i + n], data[i + n + 1], data[i + n + 2]) }
    func pose(_ n: Int) -> Pose {
      Pose(position: triple(5), rotation: SIMD4(triple(n), data[i + n + 3]))
    }
    let time = data[i] + offset
    return Sample(
      time: time,
      video: .init(
        time: data[i + 1], world: world, body: pose(17), camera: pose(21), velocity: triple(8)),
      telemetry: readings.sample(
        Telemetry(
          receivedAt: time - 0.04, flight: .flying, height: data[i + 3], velocity: triple(11),
          attitude: triple(14), gimbalPitch: data[i + 4])), returning: data[i + 2] > 0)
  }
  guard let first = frames.first, let last = frames.last, last.returning,
    last.time - first.time >= seconds, distance(last.video.body.position - XYZ(0, 1.26, 0)) < 0.18
  else {
    throw DroneFailure.refused("Route incomplete")
  }
  return frames
}

// Fixed independently of the tracker. Require contrast in both axes,
// spread across at least half the image. A noisy flat wall cannot pass
// from gain/quantisation noise alone. Also report all far-room frames.
func hasTexture(_ f: CameraFrame) -> Bool {
  let w = f.width
  let h = f.height
  var cells = 0
  for j in 0..<6 {
    for i in 0..<8 {
      var horizontal = 0
      var vertical = 0
      for y in stride(from: j * h / 6 + 3, to: (j + 1) * h / 6 - 3, by: 4) {
        for x in stride(from: i * w / 8 + 3, to: (i + 1) * w / 8 - 3, by: 4) {
          let n = y * w + x
          if abs(Int(f.luma[n - 3]) - Int(f.luma[n + 3])) >= 20 { horizontal += 1 }
          if abs(Int(f.luma[n - 3 * w]) - Int(f.luma[n + 3 * w])) >= 20 { vertical += 1 }
        }
      }
      if min(horizontal, vertical) >= 6 { cells += 1 }
    }
  }
  return cells >= 24
}

extension AircraftReadings {
  /// Synthetic camera clips begin in an already running flight. Give the
  /// controller a quarter second of steady initial conditions before the
  /// first exposure. Never invent a receipt for a dropped or late packet.
  mutating func sample(_ truth: Telemetry, clip: inout CameraFrame) -> Telemetry {
    var input = truth
    clip.time += 0.25
    if truth.receivedAt == 0 {
      for tick in 0...4 {
        input.receivedAt = Double(tick) / 20
        enqueue(input)
      }
    }
    input.receivedAt = truth.receivedAt + 0.25
    return sample(input)
  }
}
