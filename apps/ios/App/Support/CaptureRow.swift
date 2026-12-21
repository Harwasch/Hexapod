import Capture
import Foundation
import Globe
import Upload

// Keep one small summary per tile instead of retaining every frame filename
// and decoding the manifest again during each upload progress update.
struct CaptureSummary: Sendable {
  let version: Int
  let startedAt: String
  let frameCount: Int
  let engine, mode, video: String?
  let enoughViews, simulated: Bool

  init(_ manifest: CaptureManifest) {
    version = manifest.version
    frameCount = manifest.frameCount
    startedAt = manifest.startedAt
    engine = manifest.engine
    mode = manifest.mode
    video = manifest.video
    enoughViews = manifest.enoughViews
    simulated = manifest.device.hasPrefix("Simulated")
  }
}

struct CaptureRow: Identifiable, Sendable {
  var local: LocalCapture
  let isModel: Bool
  let manifest: CaptureSummary?
  let details: CaptureDetails?
  let date: Date
  let visit: ScanVisit?
  var remote: CatalogCaptureState?
  var serverUnavailable = false
  var id: String {
    guard local.quarantined else { return local.id }
    let shelf = local.directory.deletingLastPathComponent()
    if shelf.lastPathComponent == "DiscardedScans" { return "discarded/" + local.id }
    if ["Uploads", "ScanData"].contains(shelf.lastPathComponent) { return "remnant/" + local.id }
    let parent = shelf.deletingLastPathComponent()
    return (parent.lastPathComponent == "Quarantine" ? "quarantine/" : "isolated/") + local.id
  }
  static var root: URL {
    LaunchMode.current.captureRoot
  }
  init(_ local: LocalCapture) {
    self.local = local
    isModel = local.isModel || local.interrupted
    details = local.details
    visit = ScanVisit.read(local.directory)
    manifest = local.summary ?? local.manifest.map(CaptureSummary.init)
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    date =
      manifest.flatMap {
        formatter.date(from: $0.startedAt) ?? ISO8601DateFormatter().date(from: $0.startedAt)
      }
      ?? (try? local.directory.resourceValues(forKeys: [.creationDateKey]).creationDate)
      ?? .distantPast
  }
  var name: String {
    if let site = details?.siteName, !site.isEmpty { return site }
    if let name = local.upload?.name, name != "Capture", !name.isEmpty { return name }
    return date.formatted(date: .abbreviated, time: .omitted)
  }
  var symbol: String {
    guard isModel else { return "circle.hexagongrid.fill" }
    return local.frozenArea || manifest?.engine == "area" ? ModelEngine.area.symbol : ModelEngine.triangles.symbol
  }
  var video: URL { local.directory.appendingPathComponent(manifest?.video ?? "still_00000000.jpg") }
  var modelProgress: CatalogCaptureState.ModelProgress? {
    isModel ? remote?.modelProgress : nil
  }
  var cloudReady: Bool {
    if isModel { return modelProgress?.ready == true }
    return remote?.status == "complete" || local.cloudSplat != nil
  }
  var showRefine: Bool {
    if let modelProgress, modelProgress.failure == nil { return false }
    return CaptureStatus.refineVisible(upload: local.upload, remote: remote)
  }
  var route: GlobeRoute? {
    if let route = CaptureStatus.trainedRoute(upload: local.upload, remote: remote) { return route }
    if let site = details?.siteID { return GlobeRoute(siteID: site) }
    return nil
  }
  mutating func refresh(configuration: ServiceConfiguration) async {
    guard !local.interrupted else { return }
    if let upload = try? UploadState.load(
      from: local.uploadDirectory.appendingPathComponent("upload.json"))
    {
      local = LocalCapture(directory: local.directory, upload: upload)
    }
    do {
      guard let fetched = try await CaptureStatus.fetch(local, configuration: configuration) else { return }
      if isModel {
        ModelDiagnostics.recordJob(fetched.modelProgress, previous: remote?.modelProgress, for: local)
      }
      remote = fetched
      if !isModel, let route, let scanID = route.scanID {
        _ = try? CloudSplatRecord(siteID: route.siteID, scanID: scanID).saveIfChanged(for: local)
      }
      serverUnavailable = false
    } catch { if !Task.isCancelled { serverUnavailable = true } }
  }
}
