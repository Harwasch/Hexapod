import Foundation
import Networking
import Observation

/// A snapshot, never a running maximum. A worker can restart or correct a
/// measurement. In particular the job fraction is not the stage fraction.
struct AfterStop: Equatable {
  enum Action { case signIn, pickPlace, retry }
  enum Drawing { case hidden, still, turning }
  enum Surface { case mesh, path, thumbnail }
  enum Cover { case loading, picture, unavailable, none }

  static func cover(surface: Surface?, drawn: Bool, poster: Bool, reading: Bool) -> Cover {
    if drawn && (surface == .mesh || surface == .path) { return .none }
    if poster { return .picture }
    return surface == .thumbnail && !reading ? .unavailable : .loading
  }

  let status: BuildStatus
  let action: Action?
  private let stored: Bool

  // A streamed scan can reach the builder before this phone finishes sending its archive.
  var publication: BuildStatus.Stage? {
    guard stored, !status.failed else { return nil }
    switch status.stage {
    case .first, .final, .ready: return status.stage
    case .upload, .align: return nil
    }
  }

  init(upload: UploadPresentation, started: Bool, offline: Bool, issue: String?,
    server: ScanProgress?, submissionFailed: Bool = false) {
    stored = upload.phase == .stored
    if upload.canRetry, let issue {
      action = issue == "Sign in" ? .signIn : issue == "Location needed" ? .pickPlace : .retry
    } else { action = nil }

    func valid(_ value: Double?) -> Double? {
      value.flatMap { $0.isFinite && (0...1).contains($0) ? $0 : nil }
    }
    var progress = server
    progress?.stageFraction = valid(server?.stageFraction)
    let base = BuildStatus.of(upload: upload, started: started, offline: offline, server: progress)
    if base.failed {
      status = base
    } else if base.stage == .ready {
      status = BuildStatus(stage: .ready, label: base.label, fraction: valid(server?.fraction), failed: false)
    } else if base.stage != .upload {
      if server?.stage != nil {
        status = base
      } else {
        status = BuildStatus(stage: base.stage, label: base.label, fraction: valid(base.fraction), failed: false)
      }
    } else if submissionFailed && action == nil && !offline {
      status = BuildStatus(stage: .upload, label: "Failed", fraction: nil, failed: true)
    } else {
      // Stored is itself an acknowledgement. Never use a timer, sent bytes
      // or a local estimate in lieu of a missing server measurement.
      let share = server == nil && upload.phase == .stored ? 1.0 :
        (server?.step == "uploading" ? valid(server?.fraction) : nil)
      let label: String
      if offline { label = "Waiting for network" }
      else if action != nil || (started && upload.phase == .paused) { label = BuildStatus.pauseLabel(upload.pause) }
      else if server?.step == "preparing" || (!started && server == nil && upload.phase != .stored) {
        label = "Preparing"
      } else {
        label = "Uploading" + (share.map { " \(Int($0 * 100))%" } ?? "") + upload.speedAndTime
      }
      status = BuildStatus(stage: .upload, label: label, fraction: share, failed: false)
    }
  }

  var pathShare: Double? { status.stage == .upload ? status.fraction : nil }
  var fill: Double? { status.stage == .first || status.stage == .final ? status.fraction : nil }

  func litFrames(_ count: Int) -> Int {
    guard status.stage == .align, let fraction = status.fraction else { return 0 }
    return Int(fraction * Double(count))
  }

  static func surface(mesh: Bool, path: Bool) -> Surface {
    mesh ? .mesh : path ? .path : .thumbnail
  }

  static func drawing(active: Bool, covered: Bool, lowPower: Bool, hot: Bool,
    reduced: Bool, touched: Bool, busy: Bool) -> Drawing {
    guard active && !covered else { return .hidden }
    return lowPower || hot || reduced || touched || busy ? .still : .turning
  }
}

extension PlaceFeed {
  /// The quick and finished meshes share an element id. A live round
  /// ("through:..."), focus crop or another visit is not this scan's build.
  func builtVersion(scan: UUID, using transport: any APITransport = URLSessionAPITransport())
    async throws -> Int? {
    let data = try await read(base.appendingPathComponent("elements"), using: transport)
    let elements = try Self.decode([PlaceSnapshot.Element].self, data)
    return elements.lazy.filter {
      $0.layer == "real" && $0.class == "mesh-lod" && $0.lod == 0 &&
      $0.hidden != true && !$0.id.contains(":focus:") && $0.version > 0 &&
      $0.supersededAt == nil && $0.evidenceRefs?.contains(where: { $0.hasPrefix("through:") }) == false &&
      $0.evidenceRefs?.dropFirst().first.flatMap(UUID.init(uuidString:)) == scan
    }.map(\.version).max()
  }
}

#if DEBUG
  /// The isolated room advances only when the screenshot test asks. No
  /// network, timer or fixture upload state is changed by these readings.
  enum StopBoard {
    static func next(_ server: ScanProgress?) -> ScanProgress? {
      switch server?.stage {
      case nil where server == nil:
        return ScanProgress(step: "uploading", fraction: 0.4, failedStep: nil, error: nil, improve: nil)
      case nil:
        return ScanProgress(step: "aligning", fraction: nil, failedStep: nil, error: nil,
          stage: "aligning", stageFraction: 0.6, improve: nil)
      case "aligning":
        return ScanProgress(step: "meshing", fraction: nil, failedStep: nil, error: nil,
          stage: "first", stageFraction: 0.5, improve: nil)
      case "first":
        return ScanProgress(step: "meshing", fraction: nil, failedStep: nil, error: nil,
          stage: "final", stageFraction: nil, improve: nil)
      default: return nil
      }
    }
  }
#endif

/// Reset on a new layout or visibility interval, never on upload ticks.
struct DrawRetry {
  private(set) var failures = 0
  var delay: Int? { failures < 5 ? 34 << failures : nil }
  mutating func failed() { failures = min(5, failures + 1) }
  mutating func reset() { failures = 0 }
}

/// Only the UI-test board creates this object. Timestamp on the calling
/// executor so a busy main actor cannot distort shader and disk timings.
@MainActor @Observable final class PreviewTrace {
  private let start = Date()
  private(set) var text = "Saved place (milliseconds)\n"

  nonisolated func mark(_ stage: String) {
    let instant = Date()
    Task { @MainActor in record(stage, at: instant) }
  }

  func record(_ stage: String, at instant: Date = Date()) {
    text += "\(Int(instant.timeIntervalSince(start) * 1000))  \(stage)\n"
  }
}
