import Foundation
import Networking
import Observation

enum HistoryIssue {
  case offline, signIn, retry

  init(_ error: any Error) {
    if case APIError.httpStatus(401) = error { self = .signIn; return }
    switch (error as? URLError)?.code {
    case .userAuthenticationRequired: self = .signIn
    case .notConnectedToInternet, .networkConnectionLost, .dataNotAllowed, .internationalRoamingOff:
      self = .offline
    default: self = .retry
    }
  }
}

/// Keep the scan that was tapped across a server merge, including a change
/// from a standalone scan to a named place. A disappearing scan closes its tools.
struct PlaceRoute {
  enum Panel: Equatable {
    case more, scans, actions(String), share, timeOptions
    case activity, cameras, picture(UUID), expert
  }

  var sheetOpen: Bool {
    switch panel {
    case .more, .scans, .actions, .share, .timeOptions: true
    case .activity, .cameras, .picture, .expert, nil: false
    }
  }

  mutating func restoreExpert(enabled: Bool) {
    if enabled && panel == nil { panel = .expert }
  }

  mutating func dismissSheet() {
    if sheetOpen { panel = panel == .timeOptions ? .activity : nil }
  }

  mutating func closePanel() {
    if case .picture = panel { panel = .cameras }
    else { panel = nil }
  }

  mutating func showScans(_ place: ScanPlace) {
    if place.scans.count == 1, place.server.isEmpty, let row = place.latest {
      panel = .actions(row.id)
    } else if !place.timeline.isEmpty { panel = .scans }
  }
  private(set) var placeID: ScanPlace.ID?
  private(set) var scanID: String?
  var panel: Panel?

  mutating func open(_ place: ScanPlace, scan: String? = nil) {
    placeID = place.id
    scanID = scan ?? place.latest?.id
    panel = nil
  }

  mutating func reconcile(_ places: [ScanPlace]) {
    guard let placeID else { return }
    if let scanID, let owner = places.first(where: { $0.scans.contains { $0.id == scanID } }) {
      self.placeID = owner.id
      if case .actions(let id) = panel, !owner.scans.contains(where: { $0.id == id }) { panel = nil }
    } else if let remaining = places.first(where: { $0.id == placeID }) {
      if scanID != nil || remaining.latest != nil { open(remaining) }
    } else {
      self = PlaceRoute()
    }
  }
}

struct PlaceStatus: Equatable {
  let word: String
  let fraction: Double?

  init(_ word: String, _ fraction: Double? = nil) {
    self.word = word
    self.fraction = fraction.flatMap { $0.isFinite && (0...1).contains($0) ? $0 : nil }
  }

  static func scan(_ row: CaptureRow, job: ModelJob?, upload: UploadPresentation,
    issue: String? = nil) -> Self {
    if row.saving { return Self("Saving") }
    if row.local.interrupted { return Self("Incomplete") }
    let build = BuildState(capture: row, job: job)
    if build == .failed || upload.phase == .failed { return Self("Failed") }
    if upload.phase == .uploading {
      return Self("Uploading", upload.progress > 0 ? upload.progress : nil)
    }
    if row.serverUnavailable { return Self("Offline") }
    if issue == "Sign in" { return Self("Sign in") }
    if issue == "Location needed" { return Self("Select site") }
    if case .running(let value) = build {
      // A quality preference alone isn't evidence of a build or a percentage.
      if job?.phase == .running || job?.phase == .queued || row.modelProgress != nil
        || row.remote?.jobs?.isEmpty == false || row.local.upload?.jobID != nil {
        return Self("Building", value > 0 ? value : nil)
      }
    }
    if build == .ready { return Self("Ready") }
    if upload.phase == .stored { return Self("Cloud") }
    if row.local.upload?.paused == true { return Self("Paused", upload.progress) }
    return Self("Not uploaded")
  }
}

/// The reconstruction pipeline winds GLB triangles toward free space. Apple's
/// USDZ exporter makes no such promise. A reflected child can share a material
/// with an ordinary one, so leave the entire model whole if any part is unsafe.
struct TexturedWalls {
  enum Kind { case cloudGLB, phoneUSDZ }
  enum Faces { case cullBack, doubleSided }
  let canCut: Bool

  init(kind: Kind, determinants: [Float]) {
    canCut = kind == .cloudGLB && !determinants.isEmpty && determinants.allSatisfy { $0.isFinite && $0 > 0 }
  }

  func faces(cutaway: Bool) -> Faces {
    canCut && cutaway ? .cullBack : .doubleSided
  }
}

/// A viewer can be controlled by its own toolbar (globe) or the place sheet.
/// The scene and GPU resources stay in ScanViewer.
@MainActor @Observable final class PlaceViewer {
  enum Layer: String {
    case mesh = "Mesh", phone = "Phone", splat = "Phone splat", cloud = "Cloud", place = "Textured"

    func needsMesh(cloudFormat: ViewerSource.Format?) -> Bool {
      self == .mesh || (self == .cloud && cloudFormat == .splat)
    }
  }
  var choices: [Layer] = []
  private(set) var choice: Layer?
  private(set) var focus = 0
  @ObservationIgnored weak var blockSession: BlockSession?
  private(set) var moved = false

  private(set) var captureID: String?

  func bind(capture: String) {
    guard captureID != capture else { return }
    captureID = capture
    measurement.clear()
    area = nil
  }

  var axis: ViewAxis?
  var rendered = false
  var picking: Pick?
  var measurement = MeshMeasure()
  var area: SIMD3<Float>?

  func orient(_ value: ViewAxis) {
    axis = value
    moved = true
    focus += 1
  }

  func didMove() {
    axis = nil
    if !moved { moved = true }
  }

  func centre() {
    axis = nil
    moved = false
    focus += 1
  }

  var retry = 0
  var cutaway: Bool

  init(cutaway: Bool = true) { self.cutaway = cutaway }

  var canCut = false
  var shareURL: URL?
  var failed = false
  var loading = true

  func needsRetry(issue: HistoryIssue?, offline: Bool, unavailable: Bool) -> Bool {
    failed || (issue != .signIn && (offline || issue == .retry || unavailable))
  }

  func layer(available: [Layer]) -> Layer {
    if let choice, available.contains(choice) { return choice }
    return available.last ?? .mesh
  }

  func select(_ value: Layer) {
    choice = value
    axis = nil
    picking = nil
    moved = false
    retry = 0
  }
}

extension ScanPlace {
  /// The first usable visit is the canvas while the latest one is being
  /// repaired. Its progress and actions remain attached to the latest visit.
  func canvas(selected: String?, available: (CaptureRow) -> Bool) -> CaptureRow? {
    let requested = scans.first { $0.id == selected } ?? latest
    if let requested, available(requested) { return requested }
    if requested?.id != latest?.id { return requested }
    return scans.dropFirst().first(where: available) ?? requested
  }
}

/// Dismissing an outgoing sheet must not dismiss a different operation.
struct ScanOperation {
  enum Kind { case delete, refine, training, compare, site, share }
  var active: Kind?

  mutating func set(_ kind: Kind, presented: Bool) {
    if presented { active = kind }
    else if active == kind { active = nil }
  }
}

extension CaptureRow {
  /// Localize only generated titles. A person may have named a place after a date.
  var displayName: String {
    if let site = details?.siteName, !site.isEmpty { return site }
    if let title = local.upload?.name, title != "Capture", !title.isEmpty { return title }
    return date.placeDay(now: LaunchMode.current.date())
  }
}

extension ScanPlace {
  var empty: Bool { scans.isEmpty && server.isEmpty }
  var displayName: String {
    if empty { return "New place" }
    for title in scans.compactMap({ $0.visit?.name }) + server.compactMap(\.name)
      where !title.isEmpty && title != "iPhone scan" { return title }
    return latest?.displayName ?? date.placeDay(now: LaunchMode.current.date())
  }

  /// Preserve the incoming order on ties, including the first-time screen.
  static func galleryOrder(_ places: [Self], live: (Self) -> Bool) -> [Self] {
    let active = Set(places.filter(live).map(\.id))
    return places.sorted { a, b in
      if a.empty != b.empty { return !a.empty }
      if active.contains(a.id) != active.contains(b.id) { return active.contains(a.id) }
      return a.date > b.date
    }
  }

  func caption(_ row: CaptureRow?, status: (CaptureRow) -> PlaceStatus) -> PlaceStatus {
    guard let row else { return PlaceStatus(server.isEmpty ? "" : "Cloud") }
    let current = status(row)
    if row.id == latest?.id && ["Not uploaded", "Ready", "Cloud"].contains(current.word) {
      for older in scans.dropFirst() {
        let other = status(older)
        if other.word == "Building" { return other }
      }
    }
    return current
  }
}

extension CameraPicture {
  func caption(now: Date, large: Bool) -> String {
    if !large && Calendar.current.isDate(date, inSameDayAs: now) {
      return date.formatted(date: .omitted, time: .shortened)
    }
    return date.placeTimestamp(now: now)
  }
}

extension PlaceSnapshot.Sensor {
  var typeLabel: String? { kind.lowercased() == "camera" ? nil : kind }
}

extension PlaceStatus {
  static func storage(_ bytes: Int64) -> String {
    bytes == 0 ? "0 KB" : ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
  }

  var text: String {
    if let fraction { return "\(word) \(Int(fraction * 100))%" }
    return word
  }

  func title(date: Date?, now: Date = Date(), calendar: Calendar = .current) -> String {
    if word == "Cloud" {
      guard let date, date != .distantPast else { return "" }
      let current = LaunchMode.current.date(at: now)
      if calendar.isDate(date, inSameDayAs: current) { return "Today" }
      return date.placeDay(now: current, calendar: calendar)
    }
    guard word == "Ready", let date, date != .distantPast,
      let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: date),
        to: calendar.startOfDay(for: now)).day, days >= 0 else { return text }
    if days == 0 { return "Today" }
    if days == 1 { return "Yesterday" }
    return "\(days) days ago"
  }
}

extension Date {
  func placeTimestamp(now: Date = LaunchMode.current.date(), seconds: Bool = false) -> String {
    placeDay(now: now) + ", " + formatted(date: .omitted, time: seconds ? .standard : .shortened)
  }

  func placeDay(now: Date, calendar: Calendar = .current) -> String {
    if calendar.isDate(self, equalTo: now, toGranularity: .year) {
      return formatted(.dateTime.month(.abbreviated).day())
    }
    return formatted(.dateTime.year().month(.abbreviated).day())
  }
}

extension ExpertTab {
  func timestamp(_ date: Date, now: Date = LaunchMode.current.date()) -> String {
    date.placeTimestamp(now: now, seconds: self == .time)
  }
}

/// Refit the same orbit when a sheet changes the viewport. Keep the user's zoom.
struct PlaceFit {
  private var previous: Float?

  mutating func update(distance: Float, aspect: Float, radius: Float, focal: Float) -> Float {
    let scale = focal / min(1, aspect)
    let fitted = radius * sqrt(1 + scale * scale)
    defer { self.previous = fitted }
    guard let previous, previous > 0 else { return fitted }
    return previous == fitted ? distance : distance * (fitted / previous)
  }
}

enum PlaceRetry: Equatable {
  case refresh, upload, phone

  static func scan(_ row: CaptureRow, upload: UploadPresentation, issue: String?,
    signedIn: Bool, model: ModelJob.Phase?, canBuild: Bool) -> Self? {
    guard !row.saving, !row.local.interrupted, !row.local.freed else { return nil }
    let canUpload = signedIn && issue != "Sign in" && issue != "Location needed"
    if upload.phase == .failed && canUpload { return .upload }
    if model == .failed && canBuild { return .phone }
    // Manual enqueue also resumes a previously confirmed, pending request.
    // A catalog failure alone never authorizes another paid cloud job.
    if canUpload, issue == "Retry cloud", upload.phase == .stored, CloudRefineIntent.pending(for: row.local) {
      return .upload
    }
    return nil
  }
}

enum IncompleteMedia {
  static func stills(_ names: [String]) -> [String] {
    names.filter { name in
      name.utf8.count == 18 && name.hasPrefix("still_") && name.hasSuffix(".jpg")
        && name.utf8.dropFirst(6).prefix(8).allSatisfy { (48...57).contains($0) }
    }.sorted(by: >)
  }
}
