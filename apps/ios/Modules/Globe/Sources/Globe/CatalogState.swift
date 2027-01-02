import Foundation

/// A single property opens directly; multiple properties need a deliberate choice.
public func globeInitialRoute(sites: [GlobeSite]) -> GlobeRoute? {
  sites.count == 1 ? GlobeRoute(siteID: sites[0].id) : nil
}

/// Public catalog read, including the site assigned by reconstruction after upload.
/// An upload's queued job alone is never evidence that its scan is ready.
public struct CatalogCaptureState: Decodable, Sendable {
  public let status: String
  public let siteId: UUID?
  public let jobs: [Job]?
  public var resultVersion: String? { jobs?.compactMap(\.finishedAt).max() }

  public struct Job: Decodable, Sendable {
    let status: String
    let recipe: String?
    let createdAt: String
    let finishedAt: String?
    let error: String?
    let steps: [Step]
  }
  public struct Step: Decodable, Sendable {
    let stageId: String
    let status: String
    let ordinal: Int
    let metrics: Metrics
    let artifacts: [Artifact]?
  }
  struct Artifact: Decodable, Sendable {
    let kind: String
    let storageKey: String
  }
  public struct Metrics: Decodable, Sendable {
    let progress: Progress?
    let preparing: Bool
    let modelPhase: String?
    enum CodingKeys: String, CodingKey { case progress, preparing, modelPhase }
    public init(from decoder: any Decoder) throws {
      let values = try decoder.container(keyedBy: CodingKeys.self)
      modelPhase = try? values.decode(String.self, forKey: .modelPhase)
      progress = try? values.decode(Progress.self, forKey: .progress)
      preparing = (try? values.decode(Bool.self, forKey: .preparing)) ?? false
    }
  }
  public struct Progress: Decodable, Sendable {
    let done: Double
    let total: Double
    var percent: Int? {
      guard done.isFinite, total.isFinite, total > 0, done >= 0, done <= total else { return nil }
      return Int(done / total * 100)
    }
  }
  private var latestJob: Job? { jobs?.max { $0.createdAt < $1.createdAt } }
  public var fullError: String? { latestJob?.error }
  private var activeStep: Step? {
    guard let job = latestJob, job.status == "in-progress" else { return nil }
    return job.steps.filter { $0.status == "in-progress" }.min { $0.ordinal < $1.ordinal }
  }
  public var trainingPercent: Int? {
    guard let step = activeStep, step.stageId == "train", !step.metrics.preparing else { return nil }
    return step.metrics.progress?.percent
  }
  public var label: String {
    if latestJob?.status == "cancelled" { return "Failed · Processing cancelled" }
    if status == "error" || latestJob?.status == "error" {
      let step = latestJob?.steps.first { $0.status == "error" }?.stageId
        ?? ["normalize", "pose", "train"].first { fullError?.contains("stage '\($0)'") == true }
      let reason: String?
      switch step {
      case "normalize": reason = "Could not prepare capture"
      case "pose": reason = "Camera alignment failed"
      case "train": reason = "Training failed"
      default: reason = fullError == nil ? nil : "Processing failed"
      }
      return reason.map { "Failed · \($0)" } ?? "Failed"
    }
    switch status {
    case "awaiting-files", "not-started", "in-progress":
      guard let step = activeStep, step.stageId == "train", !step.metrics.preparing else { return "Processing" }
      return trainingPercent.map { "Training \($0)%" } ?? "Training"
    case "complete": return "Ready"
    default: return "Connecting…"
    }
  }
  public static func fetch(
    captureID: UUID, baseURL: URL,
    transport: any GlobeTransport = URLSessionGlobeTransport()
  ) async throws -> Self {
    try JSONDecoder().decode(
      Self.self, from: await transport.get(
        baseURL.appendingPathComponent("captures/\(captureID.uuidString)")))
  }
}

extension CatalogCaptureState {
  /// Whether a finished run left a splat to open. Photo models are complete without one.
  /// Nil: the answer doesn't list its runs.
  public var hasSplat: Bool? {
    jobs.map { jobs in
      jobs.contains { job in
        job.status == "complete" && job.steps.contains { $0.artifacts?.contains { $0.kind == "splat" } == true }
      }
    }
  }

  /// The newest Model run owns both the progress display and the published mesh.
  public var modelProgress: ModelProgress? {
    jobs?.filter { $0.recipe == "model-reconstruct" }
      .max { $0.createdAt < $1.createdAt }.map(ModelProgress.init)
  }

  public struct ModelProgress: Sendable {
    public enum Phase: String, CaseIterable, Sendable {
      case align, mesh, texture, materials, export
    }
    public let phase: Phase
    public let percent: Int
    public let ready: Bool
    public let failure: String?
    public let finishedAt: String?

    // Five equal shares of the work, not elapsed time. Preparation downloads are
    // not alignment, and a queued retry may still carry the previous step metrics.
    fileprivate init(job: Job) {
      let steps = job.steps.filter { $0.status != "not-started" }
      let mesh = steps.first { $0.stageId == "mesh" }
      ready = job.status == "complete" && mesh?.status == "complete"
        && mesh?.artifacts?.contains { $0.kind == "mesh" && $0.storageKey.hasSuffix("/model.glb") } == true
      finishedAt = job.finishedAt
      switch job.status {
      case "error", "cancelled": failure = job.error ?? job.status
      case "complete" where !ready: failure = "Missing model.glb"
      default: failure = nil
      }
      if ready {
        phase = .export
        percent = 100
      } else if job.status == "not-started" {
        phase = .align
        percent = 0
      } else if let mesh {
        if mesh.status == "complete" {
          phase = .export
          percent = 99
        } else {
          let reported = mesh.metrics.modelPhase.flatMap(Phase.init(rawValue:))
          phase = reported == .align ? .mesh : reported ?? .mesh
          let within = reported == phase ? mesh.metrics.progress?.percent ?? 0 : 0
          let index = Phase.allCases.firstIndex(of: phase) ?? 1
          percent = min(99, index * 20 + within / 5)
        }
      } else {
        let pose = steps.first { $0.stageId == "pose" }
        let normalize = steps.first { $0.stageId == "normalize" }
        phase = pose?.status == "complete" ? .mesh : .align
        if pose?.status == "complete" { percent = 20 }
        else if let pose { percent = 10 + (pose.metrics.progress?.percent ?? 0) / 10 }
        else if normalize?.status == "complete" { percent = 10 }
        else if let normalize, !normalize.metrics.preparing {
          percent = (normalize.metrics.progress?.percent ?? 0) / 10
        } else { percent = 0 }
      }
    }
  }
}
