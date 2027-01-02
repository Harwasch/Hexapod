import DroneKit
import DroneSimulated
import Foundation

/// Only static inputs. The permission boundary is part of the plan. Colours,
/// pilot, treatment, trajectory and exposures cannot affect legal witnesses.
struct ReachInputs: Encodable {
  struct Solid: Encodable {
    var low, high: P
    var wire: Bool
  }
  var version = ReachScore.version
  var roomOnly: Bool?
  var profile = SimulatedWorld.profile
  var launch: Pose
  var space: ScanSpace
  var doorway: P?
  var slope: Double
  var allowed: [SIMD2<Double>]
  var error, height: Double
  var solids: [Solid]

  // Call only after LegalViews has validated the single confirmed area.
  init(_ world: SimulatedWorld, mission: Mission, roomOnly: Bool = false) {
    self.roomOnly = roomOnly ? true : nil
    launch = world.launch
    space = world.space
    doorway = world.doorway
    slope = world.slope
    allowed = mission.mayFly[0].outline
    error = mission.mayFly[0].error
    height = mission.heightLimit
    solids = world.boxes.map { Solid(low: $0.low, high: $0.high, wire: $0.finish == .wire) }
  }

  func encoded() throws -> Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    return try encoder.encode(self)
  }

  // FNV-1a is a file locator. Always check the full input bytes on read.
  static func hash(_ data: Data) -> String {
    String(data.reduce(UInt64(14695981039346656037)) { ($0 ^ UInt64($1)) &* 1099511628211 }, radix: 16)
  }
}

/// One status per exposed patch and two per floor cell, in canonical tile order.
/// Replay sums the same Doubles in the original order, even on a cache hit.
struct ReachMask: Codable {
  typealias Status = LegalViews.Status
  let inputs: Data
  let values: Data
  let checksum: String

  static func load(
    _ scene: ReachInputs, count: Int, beside folder: URL?, shared: URL?,
    compute: () -> [Status]
  ) throws -> [Status] {
    guard let folder else { return compute() }
    let inputs = try scene.encoded()
    let scope = scene.roomOnly == true ? "room-" : ""
    let name = "\(scene.version)-\(scope)\(ReachInputs.hash(inputs)).mask"
    let local = folder.appendingPathComponent(name)
    let root = shared ?? folder
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    let file = root.appendingPathComponent(name)
    // A matrix launches independent processes. Serialize only misses for this scene.
    let fd = open(file.path + ".lock", O_CREAT | O_RDWR, 0o600)
    guard fd >= 0 else { throw DroneFailure.refused("Cannot open mask lock at \(root.path)") }
    defer { _ = close(fd) }
    guard flock(fd, LOCK_EX) == 0 else { throw DroneFailure.refused("Cannot lock \(file.path)") }
    for source in [local, file] {
      guard let bytes = try? Data(contentsOf: source),
        let mask = try? JSONDecoder().decode(Self.self, from: bytes),
        mask.inputs == inputs, mask.values.count == count,
        mask.checksum == ReachInputs.hash(mask.values)
      else { continue }
      let statuses = mask.values.compactMap(Status.init(rawValue:))
      guard statuses.count == count else { continue }
      if file != local {
        let other = source == file ? local : file
        if (try? Data(contentsOf: other)) != bytes { try bytes.write(to: other, options: .atomic) }
      }
      return statuses
    }
    let statuses = compute()
    let values = Data(statuses.map(\.rawValue))
    let bytes = try JSONEncoder().encode(
      Self(inputs: inputs, values: values, checksum: ReachInputs.hash(values)))
    try bytes.write(to: file, options: .atomic)
    if file != local { try bytes.write(to: local, options: .atomic) }
    return statuses
  }
}

/// An independent timer also covers a single pathological query or a lock wait.
/// Only the diagnostic text crosses threads. An incomplete mask is never published.
private final class MaskProgress: @unchecked Sendable {
  private let lock = NSLock()
  private var current: String? = "constructing scene and legacy surface"
  func set(_ stage: String?) {
    lock.lock()
    current = stage
    lock.unlock()
  }
  func timeout(_ message: String) {
    lock.lock()
    defer { lock.unlock() }
    guard let current else { return }
    FileHandle.standardError.write(Data("\(message) at \(current)\n".utf8))
    _exit(124)
  }
}

struct MaskDeadline {
  private let progress = MaskProgress()
  private let work: DispatchWorkItem
  init(_ world: SimulatedWorld) throws {
    let setting = ProcessInfo.processInfo.environment["SORTIE_MASK_SECONDS"] ?? "600"
    guard let seconds = Int(setting), seconds > 0, seconds <= 86400 else {
      throw DroneFailure.refused("Expected mask deadline of 1 to 86400 seconds")
    }
    let message = "Mask timeout after \(seconds)s for layout \(world.home), seed \(world.seed)"
    work = DispatchWorkItem { [progress] in progress.timeout(message) }
    DispatchQueue.global().asyncAfter(deadline: .now() + .seconds(seconds), execute: work)
  }
  func mark(_ stage: String) { progress.set(stage) }
  func finish() {
    progress.set(nil)
    work.cancel()
  }
}
