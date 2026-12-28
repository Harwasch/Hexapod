import Capture
import Foundation

#if os(iOS)
  import Observation
  import os
#endif

enum PhoneModel {
  static let key = "model.onPhone"
  static func enabled(in defaults: UserDefaults) -> Bool {
    defaults.object(forKey: key) == nil || defaults.bool(forKey: key)
  }

  static let minimumHeadroom = 1536 << 20
  struct Pause: Error {}

  static func require(available: Int, hot: Bool) throws {
    guard !hot, available > minimumHeadroom else { throw Pause() }
  }

  #if os(iOS)
    static var tooHot: Bool {
      switch ProcessInfo.processInfo.thermalState {
      case .nominal, .fair: return false
      default: return true
      }
    }

    static func checkResources() throws {
      try require(available: Int(os_proc_available_memory()), hot: tooHot)
    }
  #endif
}

enum ModelEngine: String, Codable, Sendable, CaseIterable {
  case triangles, area

  static let key = "model.engine"
  static func selected(in defaults: UserDefaults = .standard) -> Self {
    resolve(defaults.string(forKey: key))
  }
  static func resolve(_ value: String?) -> Self {
    value.flatMap(Self.init(rawValue:)) ?? .triangles
  }
  var symbol: String { self == .triangles ? "triangle" : "viewfinder" }
}

extension ScanSidecars {
  var model: URL { directory.appendingPathComponent("model.usdz") }
  var job: URL { directory.appendingPathComponent("model.json") }
  var partial: URL { directory.appendingPathComponent("building.usdz") }
  var checkpoints: URL { directory.appendingPathComponent("checkpoints") }
}

struct ModelJob: Codable, Sendable, Equatable {
  enum Phase: String, Codable { case queued, running, paused, cancelled, failed, ready }
  let id: String
  let engine: ModelEngine
  let startedAt: String
  let output: String
  var phase = Phase.queued
  var progress = 0.0
  var skipped: [Int] = []
  var error: String?
  // 53a854104 also manufactured records for pre-engine scans during discovery.
  var requested: Bool?

  static func load(for capture: LocalCapture, manifest: CaptureManifest?) throws -> Self? {
    let files = ScanSidecars(capture: capture.directory)
    let fm = FileManager.default
    let engine: ModelEngine = capture.frozenArea ? .area : .triangles
    if capture.isModel, SessionJournal.reconstructionInterrupted(in: capture.directory) {
      // The journal survives even if the last job write was lost. Only the
      // queue's initial restore adopts this record, never a live progress poll.
      var failed = Self(id: capture.id, engine: engine, startedAt: manifest?.startedAt ?? capture.id,
        output: files.model.lastPathComponent)
      failed.requested = true
      failed.phase = .failed
      failed.error = "rebuild crashed"
      return failed
    }
    guard fm.fileExists(atPath: files.job.path) else { return nil }
    let job = try JSONDecoder().decode(Self.self, from: ScanMetadata.read(files.job, limit: 1 << 20))
    guard capture.isModel, job.id == capture.id, job.engine == engine,
      job.startedAt == (manifest?.startedAt ?? capture.id), job.output == files.model.lastPathComponent,
      (0...1).contains(job.progress) else { throw CaptureError.invalidFile }
    let checkpoint = engine == .area
      ? files.directory.appendingPathComponent("area/checkpoints") : files.checkpoints
    if fm.fileExists(atPath: checkpoint.path) {
      let info = try checkpoint.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
      guard info.isDirectory == true, info.isSymbolicLink != true else { throw CaptureError.invalidFile }
    }
    if job.phase == .ready {
      guard ModelQueue.validModel(files.model) else { throw CaptureError.invalidFile }
    } else if job.requested != true && manifest?.engine == nil && !capture.frozenArea {
      return nil
    }
    return job
  }
}

enum ModelUpdate: Sendable {
  case progress(Double)
  case skipped(Int)
}

protocol ModelRebuilding: Sendable {
  /// Return only after the renderer has closed the temporary USDZ, including on cancellation.
  func build(
    _ directory: URL, engine: ModelEngine,
    update: @escaping @Sendable (ModelUpdate) async -> Void) async throws
}

/// Main actor serializes transitions and tiny atomic job records. The renderer owns all image IO.
/// A cancelled worker retains its slot until it acknowledges cancellation.
#if os(iOS)
  @Observable
#endif
@MainActor final class ModelQueue {
  #if os(iOS)
    static let shared = ModelQueue(renderer: AppleReconstruction(), defaults: .standard,
      resources: PhoneModel.checkResources)
  #endif
  private let renderer: any ModelRebuilding
  private var directories: [String: URL] = [:]
  private var pending: [String] = []
  private(set) var jobs: [String: ModelJob] = [:]
  private(set) var active: String?
  private(set) var hot = false
  private var foreground = false
  private var camera = false
  private var task: Task<Void, Never>?

  private let defaults: UserDefaults?
  private let resources: () throws -> Void
  private(set) var enabled: Bool

  init(renderer: any ModelRebuilding, defaults: UserDefaults? = nil,
    resources: @escaping () throws -> Void = {})
  {
    self.renderer = renderer
    self.defaults = defaults
    self.resources = resources
    enabled = defaults.map { PhoneModel.enabled(in: $0) } ?? true
  }

  func setEnabled(_ value: Bool) {
    defaults?.set(value, forKey: PhoneModel.key)
    enabled = value
    if !value { pauseAll() }
    pump()
  }

  // A system memory warning or disabling the setting requires explicit Play.
  // Don't immediately start the next scan while a cancelled session drains.
  func pauseAll() {
    for id in pending { pauseForPlay(id) }
    pending.removeAll()
    if let active, jobs[active]?.phase == .running || jobs[active]?.phase == .paused {
      pauseForPlay(active)
      task?.cancel()
    }
  }

  private func pauseForPlay(_ id: String) {
    transition(id, .paused)
    if jobs[id]?.phase == .paused { awaitingResume.insert(id) }
  }

  // Session.pause() and SwiftUI disappearance aren't destruction barriers. Track
  // actual lifetimes, including the last Metal command retaining a mesh owner.
  private struct Resource { weak var owner: AnyObject? }
  private var cameraResources: [Resource] = []
  private var checkingRelease = false

  func trackCamera(_ owner: AnyObject) {
    cameraResources.removeAll { $0.owner == nil }
    cameraResources.append(Resource(owner: owner))
    if active != nil { environment() }
  }

  func environment(foreground: Bool? = nil, hot: Bool? = nil, camera: Bool? = nil) {
    if let foreground { self.foreground = foreground }
    if let hot { self.hot = hot }
    if let camera { self.camera = camera }
    if blocked, let active, jobs[active]?.phase == .running {
      transition(active, .paused)
      task?.cancel()
    }
    pump()
  }

  private var blocked: Bool {
    !enabled || !foreground || hot || camera || cameraResources.contains { $0.owner != nil }
  }

  @discardableResult func restore(root: URL) async -> [LocalCapture] {
    do {
      let captures = try await Task.detached(priority: .utility) {
        try LocalCapture.recover(at: root)
      }.value
      restore(captures)
      return captures
    } catch {
      NSLog("Scan inventory unavailable: %@", ModelDiagnostics.reason(error))
      return []
    }
  }

  // Discovery never writes a job or starts a renderer. Wait for the user to
  // reopen the job before handing a persisted checkpoint to RealityKit.
  func restore(_ captures: [LocalCapture]) {
    for capture in captures {
      guard !capture.quarantined, var job = capture.savedJob, jobs[job.id] == nil else { continue }
      if [.queued, .running, .paused].contains(job.phase) {
        job.phase = .paused
        awaitingResume.insert(job.id)
      }
      directories[job.id] = capture.directory
      jobs[job.id] = job
    }
  }

  private(set) var awaitingResume = Set<String>()

  func resume(_ id: String) {
    guard enabled, active != id, awaitingResume.remove(id) != nil else { return }
    transition(id, .queued)
    pending.append(id)
    pump()
  }

  nonisolated static func manifest(_ directory: URL) -> CaptureManifest? {
    guard let manifest = try? ScanMetadata.manifest(directory), manifest.mode == "model"
    else { return nil }
    return manifest
  }

  func enqueue(_ directory: URL, manifest: CaptureManifest) {
    enqueue(directory, summary: CaptureSummary(manifest))
  }

  func enqueue(_ directory: URL, summary manifest: CaptureSummary) {
    guard manifest.mode == "model" else { return }
    enqueue(
      directory, engine: manifest.engine == "area" ? .area : .triangles, start: manifest.startedAt)
  }

  func enqueueFrozen(_ capture: LocalCapture) {
    guard !capture.quarantined, capture.interrupted, capture.frozenArea else { return }
    enqueue(capture.directory, engine: .area, start: capture.id)
  }

  private func enqueue(_ directory: URL, engine: ModelEngine, start: String) {
    let id = directory.lastPathComponent
    guard enabled, jobs[id] == nil, FileManager.default.fileExists(atPath: directory.path),
      StoredScan.read(directory) == nil else { return }
    let files = ScanSidecars(capture: directory)
    directories[id] = directory
    var job = ModelJob(
      id: id, engine: engine, startedAt: start, output: files.model.lastPathComponent)
    job.requested = true
    if Self.validModel(files.model) {
      job.phase = .ready
      job.progress = 1
      job.error = nil
    } else {
      job.phase = .queued
      pending.append(id)
    }
    jobs[id] = job
    persist(id)
    pump()
  }

  func cancel(_ id: String) {
    guard let phase = jobs[id]?.phase, phase != .ready else { return }
    awaitingResume.remove(id)
    pending.removeAll { $0 == id }
    transition(id, .cancelled)
    if active == id { task?.cancel() }
  }

  func retry(_ id: String) {
    guard enabled, active != id, let phase = jobs[id]?.phase, phase == .failed || phase == .cancelled else { return }
    jobs[id]?.error = nil
    transition(id, .queued)
    pending.append(id)
    pump()
  }

  func forget(_ id: String) {
    guard active != id else { return }
    awaitingResume.remove(id)
    pending.removeAll { $0 == id }
    directories[id] = nil
    jobs[id] = nil
  }

  private func persist(_ id: String) {
    guard let job = jobs[id], let directory = directories[id] else { return }
    let files = ScanSidecars(capture: directory)
    do {
      try FileManager.default.createDirectory(
        at: files.directory, withIntermediateDirectories: true)
      try JSONEncoder().encode(job).write(to: files.job, options: .atomic)
    } catch {
      jobs[id]?.phase = .failed
      jobs[id]?.error = ModelDiagnostics.reason(error)
      if active == id { task?.cancel() }
    }
  }

  private func transition(_ id: String, _ phase: ModelJob.Phase) {
    jobs[id]?.phase = phase
    persist(id)
  }

  private func receive(_ event: ModelUpdate, for id: String) {
    guard active == id, jobs[id]?.phase == .running else { return }
    switch event {
    case .progress(let value):
      guard value.isFinite else { return }
      let previous = jobs[id]?.progress ?? 0
      jobs[id]?.progress = min(1, max(0, value))
      if Int(previous * 100) == Int((jobs[id]?.progress ?? 0) * 100) { return }
    case .skipped(let index): jobs[id]?.skipped.append(index)
    }
    persist(id)
  }

  private func pump() {
    guard active == nil, !pending.isEmpty, enabled, foreground, !camera else { return }
    if hot {
      for id in pending where jobs[id]?.phase == .queued { transition(id, .paused) }
      return
    }
    if cameraResources.contains(where: { $0.owner != nil }) {
      guard !checkingRelease else { return }
      checkingRelease = true
      Task { [weak self] in
        try? await Task.sleep(for: .milliseconds(100))
        self?.checkingRelease = false
        self?.pump()
      }
      return
    }
    while !pending.isEmpty {
      let id = pending.removeFirst()
      guard let directory = directories[id], let job = jobs[id],
        job.phase == .queued || job.phase == .paused
      else { continue }
      do { try resources() } catch {
        pauseForPlay(id)
        continue
      }
      let files = ScanSidecars(capture: directory)
      jobs[id]?.skipped = []
      transition(id, .running)
      guard jobs[id]?.phase == .running else { continue }
      active = id
      task = Task { [renderer] in
        defer {
          self.active = nil
          self.task = nil
          self.pump()
        }
        var started = false
        do {
          try Task.checkCancellation()
          try await Task.detached(priority: .utility) {
            try SessionJournal.reconstruction(in: directory)
          }.value
          started = true
          try Task.checkCancellation()
          if FileManager.default.fileExists(atPath: files.partial.path) {
            try FileManager.default.removeItem(at: files.partial)
          }
          try await renderer.build(directory, engine: job.engine) { update in
            await self.receive(update, for: id)
          }
          try Task.checkCancellation()
          guard Self.validModel(files.partial) else { throw CaptureError.invalidFile }
          if FileManager.default.fileExists(atPath: files.model.path) {
            try FileManager.default.removeItem(at: files.model)
          }
          try FileManager.default.moveItem(at: files.partial, to: files.model)
          self.jobs[id]?.progress = 1
          self.transition(id, .ready)
        } catch {
          try? FileManager.default.removeItem(at: files.partial)
          if self.jobs[id]?.phase == .paused {
            if self.enabled && !self.awaitingResume.contains(id) { self.pending.insert(id, at: 0) }
          } else if !Task.isCancelled && error is PhoneModel.Pause {
            self.pauseForPlay(id)
          } else if !Task.isCancelled {
            self.jobs[id]?.error = ModelDiagnostics.reason(error)
            self.transition(id, .failed)
          }
        }
        if started, let outcome = self.jobs[id]?.phase.rawValue {
          do {
            try await Task.detached(priority: .utility) {
              try SessionJournal.reconstruction(in: directory, outcome: outcome)
            }.value
          } catch {
            self.jobs[id]?.error = ModelDiagnostics.reason(error)
            self.pending.removeAll { $0 == id }
            self.awaitingResume.remove(id)
            self.transition(id, .failed)
          }
        }
      }
      return
    }
  }

  // USDZ is a ZIP container. Require a local header and end-of-central-directory record.
  nonisolated static func validModel(_ url: URL) -> Bool {
    guard let handle = try? FileHandle(forReadingFrom: url) else { return false }
    defer { try? handle.close() }
    guard (try? handle.read(upToCount: 4)) == Data([80, 75, 3, 4]),
      let size = try? handle.seekToEnd(), size >= 52
    else { return false }
    do {
      try handle.seek(toOffset: size - min(size, 65557))
      let tail = try handle.readToEnd() ?? Data()
      return tail.dropLast(18).range(of: Data([80, 75, 5, 6])) != nil
    } catch { return false }
  }
}
