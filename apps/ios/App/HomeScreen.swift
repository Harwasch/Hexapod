import AVFoundation
import AVKit
import Capture
import Foundation
import Globe
import LiveSplat
import SwiftUI
import UIKit
import Upload

@MainActor struct HomeScreen: View {
  @State private var registry = PieceRegistry()
  var body: some View {
    NavigationStack { CameraHost(registry: registry) }
      .tint(HexStyle.amber)
      .preferredColorScheme(.dark)
  }
}

enum UIFixtureLaunch {
  static var active: Bool { LaunchMode.current.usesFixtureProviders }
}

/// Shared with the hidden benchmark screen, so not file-private.
enum HexStyle {
  static let background = Color(red: 13 / 255, green: 21 / 255, blue: 23 / 255)
  static let panel = Color(red: 20 / 255, green: 32 / 255, blue: 35 / 255)
  static let text = Color(red: 228 / 255, green: 236 / 255, blue: 233 / 255)
  static let muted = Color(red: 138 / 255, green: 160 / 255, blue: 155 / 255)
  static let teal = Color(red: 63 / 255, green: 208 / 255, blue: 201 / 255)
  static let amber = Color(red: 1, green: 181 / 255, blue: 71 / 255)
}

@MainActor private var interruptedIcon: some View {
  Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.red)
    .accessibilityLabel("Incomplete local scan").accessibilityIdentifier("capture.interrupted")
}

@MainActor struct CapturesScreen: View {
  let registry: PieceRegistry
  @State private var captures: [CaptureRow] = []
  @State private var queue = CaptureUploadQueue.shared
  @State private var unavailable = false
  @Environment(\.scenePhase) private var phase
  init(registry: PieceRegistry) { self.registry = registry }

  var body: some View {
    ScrollView {
      LazyVStack(spacing: 12) {
        if unavailable {
          Label("Unavailable", systemImage: "wifi.exclamationmark").padding(32)
        } else if captures.isEmpty {
          Label("No scans yet", systemImage: "square.stack").padding(48)
            .accessibilityIdentifier("captures.empty")
        }
        ForEach(captures) { capture in
          NavigationLink {
            CaptureDetailScreen(registry: registry, capture: capture)
          } label: {
            HStack(spacing: 14) {
              CaptureThumbnail(video: capture.video)
                .frame(width: 76, height: 76).clipShape(RoundedRectangle(cornerRadius: 12))
              VStack(alignment: .leading, spacing: 6) {
                Text(capture.name).font(.system(size: 16, weight: .semibold)).lineLimit(1)
              }.frame(maxWidth: .infinity, alignment: .leading)
              VStack(spacing: 8) {
                if capture.local.interrupted {
                  interruptedIcon
                } else {
                  CaptureQualityBadge(quality: CaptureQuality(phone: capture.local.phoneSplat != nil,
                    cloud: capture.cloudReady),
                    model: capture.isModel)
                  UploadIndicator(upload: queue.presentation(for: capture.local, backgrounded: phase == .background))
                  ReconstructionStatus(capture: capture, compact: true)
                }
              }
            }
            .padding(12).background(HexStyle.panel, in: RoundedRectangle(cornerRadius: 18))
          }
          .buttonStyle(.plain)
          .accessibilityElement(children: .contain)
          .accessibilityIdentifier("capture.row.\(capture.id)")
          .contextMenu {
            if let record = capture.local.phoneSplat {
              ShareLink(item: record.url(for: capture.local)) { Label("Phone PLY", systemImage: "iphone") }
                .accessibilityIdentifier(TrainingID.share)
            }
            if let url = capture.local.cloudSplat?.shareURL(webBaseURL: registry.configuration.webBaseURL) {
              ShareLink(item: url) { Label("Cloud scan", systemImage: "cloud") }
                .accessibilityIdentifier(TrainingID.shareCloud)
            }
          }
        }
      }.padding(20)
    }
    .background(HexStyle.background).foregroundStyle(HexStyle.text)
    .navigationBarBackButtonHidden().toolbar(.hidden, for: .navigationBar)
    .safeAreaInset(edge: .top, spacing: 0) { CapturePageHeader() }
    .refreshable { await reload() }
    .task(id: phase == .active ? queue.uploadRevision : nil) {
      guard phase == .active else { return }
      while !Task.isCancelled {
        await reload()
        if LaunchMode.current.isUITest || captures.contains(where: { $0.serverUnavailable }) { return }
        do { try await Task.sleep(for: .seconds(3)) } catch { return }
      }
    }
  }
  private func reload() async {
    do {
      let root = CaptureRow.root
      var rows = try await Task.detached(priority: .utility) {
        try LocalCapture.list(at: root).map(CaptureRow.init).sorted { $0.date > $1.date }
      }.value
      guard !Task.isCancelled else { return }
      let previous = Dictionary(
        uniqueKeysWithValues: captures.compactMap { row in
          row.remote.map { (row.id, $0) }
        })
      for index in rows.indices { rows[index].remote = previous[rows[index].id] }
      captures = rows
      unavailable = false
      for index in rows.indices {
        guard !Task.isCancelled else { return }
        await rows[index].refresh(configuration: registry.configuration)
        guard !Task.isCancelled else { return }
        captures = rows
      }
      captures = rows
      unavailable = false
    } catch { unavailable = true }
  }
}

private struct CaptureQualityBadge: View {
  let quality: CaptureQuality
  let model: Bool
  var body: some View {
    HStack(spacing: 6) {
      if quality.phone {
        Image(systemName: "iphone").accessibilityLabel("Phone splat")
          .accessibilityIdentifier(TrainingID.phoneBadge)
      }
      if quality.cloud {
        if model {
          Image(systemName: "cube.fill").accessibilityLabel("Cloud mesh")
            .accessibilityIdentifier(TrainingID.cloudBadge)
        } else {
          Image(systemName: "cloud.fill").accessibilityLabel("Cloud splat")
            .accessibilityIdentifier(TrainingID.cloudBadge)
        }
      }
    }.font(.system(size: 12)).foregroundStyle(HexStyle.teal)
  }
}

@MainActor private struct CapturePageHeader: View {
  @Environment(\.dismiss) private var dismiss
  var body: some View {
    HStack(spacing: 12) {
      Button {
        dismiss()
      } label: {
        Image(systemName: "chevron.left").font(.system(size: 20, weight: .medium))
          .foregroundStyle(HexStyle.text).frame(width: 44, height: 44)
          .background(HexStyle.panel, in: Circle())
      }.accessibilityLabel("Back").accessibilityIdentifier("captures.back")
      Text("Captures").font(.system(size: 28, weight: .semibold))
      Spacer()
    }.padding(.horizontal, 20).padding(.top, 16)
      .background(HexStyle.background)
  }
}

@MainActor private struct CaptureDetailScreen: View {
  let registry: PieceRegistry
  @State var capture: CaptureRow
  @State private var player: AVPlayer?
  @State private var deleteConfirmation = false
  @State private var refineConfirmation = false
  @State private var training = false
  @State private var viewing = false
  private var viewerSource: ViewerSource? {
    ViewerSource(capture: capture.local, api: registry.configuration.apiRoot,
      remote: capture.remote, fixture: LaunchMode.current.isUITest)
  }
  @State private var refining = false
  @State private var refineFailed = false
  @State private var deleteFailed = false
  @State private var connectionRetry = 0
  @State private var queue = CaptureUploadQueue.shared
  @Environment(\.scenePhase) private var phase
  @State private var shareOptions = false
  private var upload: UploadPresentation {
    queue.presentation(for: capture.local, backgrounded: phase == .background)
  }
  @Environment(\.dismiss) private var dismiss
  var body: some View {
    ScrollView {
      VStack(spacing: 20) {
        if let route = capture.route {
          GlobeScreen(registry: registry, route: route).frame(height: 360)
            .clipShape(RoundedRectangle(cornerRadius: 18))
            .accessibilityIdentifier("capture.trainedScan")
        } else if let player {
          VideoPlayer(player: player).frame(height: 300)
            .clipShape(RoundedRectangle(cornerRadius: 18))
            .accessibilityLabel("Scan replay")
        } else {
          CaptureThumbnail(video: capture.video).frame(height: 300)
            .clipShape(RoundedRectangle(cornerRadius: 18))
        }
        if viewerSource != nil || FileManager.default.fileExists(
          atPath: ScanSidecars(capture: capture.local.directory).meshURL.path) {
          Button { viewing = true } label: {
            if capture.isModel {
              Image(systemName: viewerSource == nil ? "viewfinder" : "cube.fill")
                .frame(width: 44, height: 44).accessibilityLabel("View model")
            } else {
              Label("View 3D", systemImage: "cube").frame(maxWidth: .infinity, minHeight: 44)
            }
          }
          .buttonStyle(.bordered).accessibilityIdentifier("capture.viewer")
        }
        if capture.local.canTrainSplat {
          Button { training = true } label: {
            Label(capture.local.phoneSplat == nil ? "Train on phone" : "View splat", systemImage: "sparkles")
              .font(.headline).frame(maxWidth: .infinity).frame(height: 56)
          }.buttonStyle(.borderedProminent).tint(HexStyle.teal)
            .accessibilityIdentifier(TrainingID.start)
        }
        if !capture.isModel { Text(capture.name).font(.title2.weight(.semibold)) }
        ReconstructionStatus(capture: capture, compact: false)
        if capture.isModel && refining { ProgressView() }
        if capture.showRefine {
          Button {
            refineConfirmation = true
          } label: {
            if capture.isModel {
              Image(systemName: "cube").font(.title2).frame(width: 44, height: 44)
                .accessibilityLabel("Refine model in cloud")
            } else {
              Label {
                Text("Refine in cloud")
              } icon: {
                Image(systemName: "cloud").overlay(alignment: .topTrailing) {
                  Image(systemName: "sparkles").font(.system(size: 9)).offset(x: 5, y: -3)
                }
              }
            }
          }
          .buttonStyle(.borderedProminent).frame(minHeight: 44)
          .accessibilityIdentifier("capture.refine")
          .disabled(
            refining || capture.manifest?.enoughViews == false || !CaptureStatus.refineEnabled(
              upload: capture.local.upload, remote: capture.remote,
              unavailable: capture.serverUnavailable))
        }
        if refineFailed {
          if capture.isModel {
            Image(systemName: "exclamationmark.icloud").foregroundStyle(.red)
              .accessibilityLabel("Refinement failed")
          } else {
            Image(systemName: "exclamationmark.icloud").accessibilityLabel("Refinement failed")
              .font(.footnote)
          }
        }
        if capture.serverUnavailable {
          Button { connectionRetry += 1 } label: {
            if capture.isModel {
              Image(systemName: "arrow.clockwise").frame(width: 44, height: 44)
                .accessibilityLabel("Retry connection")
            } else { Text("Retry connection") }
          }.frame(minHeight: 44)
        }
        if !capture.isModel, let error = capture.remote?.fullError {
          Text(error).font(.footnote).textSelection(.enabled)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        if let route = capture.route {
          NavigationLink {
            GlobeScreen(registry: registry, route: route)
          } label: {
            Label("Open on globe", systemImage: "globe.americas")
          }
          .frame(minHeight: 44).accessibilityIdentifier("capture.openGlobe")
        } else if !capture.isModel {
          Image(systemName: "globe.americas").accessibilityLabel("Not mapped yet")
            .foregroundStyle(HexStyle.muted).frame(minHeight: 44)
        }
        if !capture.isModel, let url = capture.local.cloudSplat?.shareURL(webBaseURL: registry.configuration.webBaseURL) {
          ShareLink(item: url) { Label("Share cloud scan", systemImage: "cloud") }
            .frame(minHeight: 48).accessibilityIdentifier(TrainingID.shareCloud)
        }
        HStack(spacing: 32) {
          share
          Button(role: .destructive) {
            deleteConfirmation = true
          } label: {
            if capture.isModel {
              Image(systemName: "trash").frame(width: 44, height: 44).accessibilityLabel("Delete")
            } else { Label("Delete", systemImage: "trash") }
          }.frame(minHeight: 44).accessibilityIdentifier("capture.delete")
            .disabled(!queue.canDelete(capture.local))
        }
        if deleteFailed {
          if capture.isModel {
            Image(systemName: "exclamationmark.circle").foregroundStyle(.red).accessibilityLabel("Delete failed")
          } else { Label("Delete failed", systemImage: "exclamationmark.circle") }
        }
      }.padding(20)
    }
    .background(HexStyle.background).foregroundStyle(HexStyle.text)
    .navigationTitle(capture.isModel ? "" : "Scan").navigationBarTitleDisplayMode(.inline)
    .toolbar(.visible, for: .navigationBar)
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("capture.detail")
    .toolbar {
      ToolbarItem(placement: .topBarTrailing) {
        HStack(spacing: 4) {
          if capture.local.interrupted { interruptedIcon }
          else { UploadIndicator(upload: upload).accessibilityIdentifier("capture.status") }
          if upload.canRetry && !capture.local.interrupted {
            if APICredentials.token.isEmpty {
              NavigationLink { SettingsScreen(registry: registry) } label: {
                Image(systemName: "person.crop.circle").frame(width: 44, height: 44)
              }.accessibilityLabel("Sign in")
            } else {
              Button {
                Task { await queue.enqueue(capture.local) }
              } label: {
                Image(systemName: "arrow.clockwise").frame(width: 44, height: 44)
              }.accessibilityLabel("Retry upload").accessibilityIdentifier("capture.retry")
            }
          }
        }
      }
    }
    .fullScreenCover(isPresented: $viewing) {
      ScanViewer(capture: capture.local, source: viewerSource)
    }
    .fullScreenCover(isPresented: $training) {
      TrainingScreen(capture: capture.local, registry: registry) { training = false }
    }
    .alert(
      "Refine in cloud?", isPresented: $refineConfirmation
    ) {
      Button("Refine in cloud") {
        refining = true
        refineFailed = false
        Task {
          do {
            try await CaptureUploadQueue.shared.refineInCloud(capture.local)
            var updated = capture
            await updated.refresh(configuration: registry.configuration)
            capture = updated
          } catch {
            refineFailed = true
            if capture.isModel {
              UploadDiagnostics.record(error, in: capture.local.uploadDirectory,
                captureID: capture.id, phase: .refine)
            }
          }
          refining = false
        }
      }.accessibilityIdentifier(TrainingID.confirm)
      Button("Cancel", role: .cancel) {}.accessibilityIdentifier(TrainingID.decline)
    } message: {
      if !capture.isModel {
        Text("Estimated cost: \(CaptureStatus.cloudRefineEstimatedCost) per scan. Your upload is already stored.")
      }
    }
    .confirmationDialog(
      "Delete local scan?", isPresented: $deleteConfirmation, titleVisibility: .visible
    ) {
      Button("Delete local scan", role: .destructive) {
        // An active uploader owns these files. Deletion is available once it stops.
        do {
          if FileManager.default.fileExists(atPath: capture.local.uploadDirectory.path) {
            try FileManager.default.removeItem(at: capture.local.uploadDirectory)
          }
          try ScanSidecars(capture: capture.local.directory).remove()
          let results = PhoneSplatRecord.directory(for: capture.local)
          if FileManager.default.fileExists(atPath: results.path) { try FileManager.default.removeItem(at: results) }
          try FileManager.default.removeItem(at: capture.local.directory)
          dismiss()
        } catch { deleteFailed = true }
      }
      .accessibilityIdentifier("capture.confirmDelete")
      Button("Cancel", role: .cancel) {}
    } message: {
      if !capture.isModel && !capture.local.interrupted { Text("The uploaded copy stays on the server.") }
    }
    .task {
      if !LaunchMode.current.isUITest && !capture.local.interrupted && capture.local.hasVideo { player = AVPlayer(url: capture.video) }
    }
    .task(id: [connectionRetry, queue.uploadRevision]) {
      capture.serverUnavailable = false
      while !Task.isCancelled {
        var updated = capture
        await updated.refresh(configuration: registry.configuration)
        guard !Task.isCancelled else { return }
        capture = updated
        if LaunchMode.current.isUITest || capture.serverUnavailable { return }
        do { try await Task.sleep(for: .seconds(3)) } catch { return }
      }
    }
    .onChange(of: capture.modelProgress?.ready) { _, ready in
      if ready == true, viewerSource != nil { viewing = true }
    }
    .onDisappear { player?.pause() }
  }

  // Keep media sharing one tap away when there is no diagnostics file. Never
  // attach a local log to a photo or video without an explicit selection.
  private var share: some View {
    let log = UploadDiagnostics.file(in: capture.local.uploadDirectory)
    return Group {
      if capture.local.interrupted {
        ShareLink(item: capture.local.directory) {
          Image(systemName: "square.and.arrow.up").frame(width: 44, height: 44)
        }.accessibilityLabel("Share local scan")
      } else if FileManager.default.fileExists(atPath: log.path) {
        Button { shareOptions = true } label: {
          Image(systemName: "square.and.arrow.up").frame(width: 44, height: 44)
        }.accessibilityLabel("Share")
        .popover(isPresented: $shareOptions) {
          HStack(spacing: 16) {
            ShareLink(item: capture.video) {
              Image(systemName: capture.video.pathExtension == "jpg" ? "photo" : "video")
                .frame(width: 44, height: 44)
            }.accessibilityLabel("Share")
            ShareLink(item: log) {
              Image(systemName: "doc.text.magnifyingglass").frame(width: 44, height: 44)
            }.accessibilityLabel("Share diagnostics").accessibilityIdentifier("capture.diagnostics")
          }.padding().presentationCompactAdaptation(.popover)
        }
      } else {
        ShareLink(item: capture.video) {
          Image(systemName: "square.and.arrow.up").frame(width: 44, height: 44)
        }.accessibilityLabel("Share")
      }
    }.frame(minHeight: 44).accessibilityIdentifier("capture.share")
  }
}

@MainActor private struct CaptureThumbnail: View {
  let video: URL
  @State private var thumbnail: UIImage?
  var body: some View {
    ZStack {
      HexStyle.panel
      if let thumbnail {
        Image(uiImage: thumbnail).resizable().scaledToFill()
      } else {
        Image(systemName: "video").foregroundStyle(HexStyle.muted)
      }
    }.clipped().accessibilityHidden(true)
      .task(id: video) {
        if video.pathExtension == "jpg" {
          thumbnail = await CapturePreview.image(directory: video.deletingLastPathComponent())
          return
        }
        let generator = AVAssetImageGenerator(asset: AVURLAsset(url: video))
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: 600, height: 600)
        if let result = try? await generator.image(at: .zero), !Task.isCancelled {
          thumbnail = UIImage(cgImage: result.image)
        }
      }
  }
}

struct PausedUploadLabel: View {
  let upload: UploadState

  init?(_ upload: UploadState?) {
    guard let upload, upload.paused == true, !upload.uploadComplete else { return nil }
    self.upload = upload
  }

  var body: some View {
    Label(upload.progressLabel, systemImage: "pause.circle")
      .accessibilityLabel(upload.transferLabel)
  }
}

struct UploadIndicator: View {
  let upload: UploadPresentation

  var body: some View {
    Group {
      switch upload.phase {
      case .uploading:
        ZStack {
          Circle().stroke(HexStyle.muted.opacity(0.3), lineWidth: 3)
          Circle().trim(from: 0, to: upload.progress)
            .stroke(HexStyle.teal, style: StrokeStyle(lineWidth: 3, lineCap: .round))
            .rotationEffect(.degrees(-90))
          if upload.progress == 0 {
            ProgressView().controlSize(.small)
          } else {
            Text(upload.percent).font(.system(size: 11, weight: .semibold, design: .monospaced))
          }
        }.frame(width: 38, height: 38).padding(3)
          .accessibilityElement(children: .ignore).accessibilityLabel("Uploading \(upload.percent)")
      case .paused:
        Label(upload.percent, systemImage: "pause.circle")
          .labelStyle(.titleAndIcon).font(.subheadline.monospacedDigit())
          .foregroundStyle(HexStyle.amber).accessibilityLabel("Paused \(upload.percent)")
      case .failed:
        Image(systemName: "exclamationmark.icloud").foregroundStyle(.red)
          .accessibilityLabel("Upload failed")
      case .stored:
        Image(systemName: "checkmark.icloud").foregroundStyle(HexStyle.teal)
          .accessibilityLabel("Stored in cloud")
      }
    }.fixedSize()
  }
}

private struct ModelSteps: View {
  typealias Phase = CatalogCaptureState.ModelProgress.Phase
  let progress: CatalogCaptureState.ModelProgress
  let compact: Bool

  private func symbol(_ phase: Phase) -> String {
    switch phase {
    case .align: "viewfinder"
    case .mesh: "cube"
    case .texture: "paintbrush"
    case .materials: "circle.lefthalf.filled"
    case .export: "square.and.arrow.up"
    }
  }

  private func color(_ phase: Phase) -> Color {
    if progress.ready { return HexStyle.teal }
    if phase == progress.phase { return progress.failure == nil ? HexStyle.amber : .red }
    return Phase.allCases.prefix(while: { $0 != progress.phase }).contains(phase)
      ? HexStyle.teal : HexStyle.muted
  }

  var body: some View {
    HStack(spacing: compact ? 4 : 12) {
      ForEach(compact ? [progress.phase] : Phase.allCases, id: \.self) { phase in
        VStack(spacing: 6) {
          Image(systemName: phase == progress.phase && progress.failure != nil
            ? "exclamationmark.circle.fill" : symbol(phase))
          if !compact {
            Circle().frame(width: 5, height: 5)
              .opacity(phase == progress.phase || progress.ready ? 1 : 0.35)
          }
        }.foregroundStyle(color(phase))
      }
      Text("\(progress.percent)%").monospacedDigit()
    }
    .font(compact ? .caption : .headline)
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(progress.failure == nil ? progress.phase.rawValue : "Model reconstruction failed")
    .accessibilityValue("\(progress.percent)%")
    .accessibilityIdentifier("capture.modelProgress")
  }
}

private struct ReconstructionStatus: View {
  let capture: CaptureRow
  let compact: Bool

  var body: some View {
    if capture.isModel {
      if let progress = capture.modelProgress, !compact || !progress.ready {
        ModelSteps(progress: progress, compact: compact)
      }
    } else if capture.local.upload?.uploadComplete == true, let remote = capture.remote,
      remote.status != "complete", remote.jobs?.isEmpty == false {
      HStack(spacing: 4) {
        Image(systemName: remote.label.hasPrefix("Failed") ? "exclamationmark.triangle" : "gearshape")
        if let percent = remote.label.split(separator: " ").last, percent.hasSuffix("%") {
          Text(String(percent)).monospacedDigit()
        }
      }.font(.caption).foregroundStyle(HexStyle.amber)
        .accessibilityElement(children: .ignore).accessibilityLabel(remote.label)
    }
  }
}

private struct CaptureRow: Identifiable, Sendable {
  var local: LocalCapture
  let isModel: Bool
  let manifest: CaptureManifest?
  let details: CaptureDetails?
  let date: Date
  var remote: CatalogCaptureState?
  var serverUnavailable = false
  var id: String { local.id }
  static var root: URL {
    LaunchMode.current.captureRoot
  }
  init(_ local: LocalCapture) {
    self.local = local
    isModel = local.isModel || local.interrupted
    details = local.details
    manifest = try? JSONDecoder().decode(
      CaptureManifest.self,
      from: Data(contentsOf: local.directory.appendingPathComponent("manifest.json")))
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
    isModel ? nil : CaptureStatus.trainedRoute(upload: local.upload, remote: remote)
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
      if let route, let scanID = route.scanID {
        try? CloudSplatRecord(siteID: route.siteID, scanID: scanID).saveIfChanged(for: local)
      }
      serverUnavailable = false
    } catch { if !Task.isCancelled { serverUnavailable = true } }
  }
}

@MainActor struct GlobeScreen: View {
  @Environment(\.dismiss) private var dismiss
  let registry: PieceRegistry
  let route: GlobeRoute?
  @AppStorage("hex.testflight.debugEnabled") private var testing = false
  init(registry: PieceRegistry, route: GlobeRoute? = nil) {
    self.registry = registry
    self.route = route
  }
  private var debugChoices: Bool {
    #if DEBUG
      true
    #else
      PieceRegistry.menuAvailable(
        debug: false, receipt: Bundle.main.appStoreReceiptURL?.lastPathComponent, enabled: testing)
    #endif
  }
  var body: some View {
    let choice =
      LaunchMode.current.isUITest ? "fake" : (debugChoices ? registry.choice("globe") : "real")
    Group {
      if let source = try? registry.globeSources.resolve(choice) {
        GlobeView(
          source: LaunchMode.current.emptyGlobe
            ? FakeGlobeDataSource(includeScans: false) : source,
          route: route, webBaseURL: registry.configuration.webBaseURL,
          fixture: choice == "fake", uiTestMode: LaunchMode.current.isUITest
        )
        .overlay(alignment: .bottomLeading) {
          if choice == "fake" {
            Text("Simulated").font(.caption).padding(8)
              .background(.regularMaterial, in: Capsule()).padding(16)
          }
        }
      } else {
        Label("Server unavailable", systemImage: "wifi.exclamationmark")
          .overlay(alignment: .topLeading) {
            Button("Back", systemImage: "chevron.left") { dismiss() }
              .accessibilityIdentifier("globe.back")
          }
      }
    }
    .background(HexStyle.background)
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("globe.screen")
    .navigationBarBackButtonHidden()
    .toolbar(.hidden, for: .navigationBar)
  }
}

@MainActor struct SettingsScreen: View {
  @Environment(\.dismiss) private var dismiss
  let registry: PieceRegistry
  @AppStorage("model.video") private var modelVideo = false
  @State private var token = ""
  @State private var saved = false
  @State private var saveFailed = false
  @FocusState private var editingToken: Bool
  @State private var showTesting = false
  @AppStorage("hex.testflight.debugEnabled") private var testing = false
  init(registry: PieceRegistry) { self.registry = registry }
  private var testingAvailable: Bool {
    #if DEBUG
      true
    #else
      Bundle.main.appStoreReceiptURL?.lastPathComponent == "sandboxReceipt"
    #endif
  }
  var body: some View {
    Form {
      Section {
        Toggle(isOn: $modelVideo) { Label("4K video", systemImage: "cube") }
          .accessibilityLabel("Model, 4K video").accessibilityIdentifier("model.video")
      }
      Section { LiveSplatSettingsRow(preference: registry.liveSplatPreference) }
      Section("Server") {
        Text(registry.configuration.baseURL?.absoluteString ?? "Not configured")
          .font(.footnote).foregroundStyle(HexStyle.muted).textSelection(.enabled)
          .accessibilityIdentifier("settings.server")
        SecureField("Write token", text: $token)
          .focused($editingToken).submitLabel(.done).onSubmit { editingToken = false }
          .textContentType(.password).textInputAutocapitalization(.never).autocorrectionDisabled()
          .accessibilityIdentifier("settings.token")
        Button(saved ? "Saved" : "Sign in") {
          editingToken = false
          do {
            try APICredentials.setWriteToken(token)
            saved = true
            saveFailed = false
            Task { await CaptureUploadQueue.shared.resumeQueued() }
          } catch { saveFailed = true }
        }.frame(minHeight: 44).accessibilityIdentifier("settings.signIn")
          .disabled(token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        if !token.isEmpty {
          Button("Sign out") {
            do {
              try APICredentials.setWriteToken("")
              token = ""
              saved = false
              saveFailed = false
            } catch { saveFailed = true }
          }.frame(minHeight: 44).accessibilityIdentifier("settings.signOut")
        }
        if saveFailed { Label("Sign-in failed", systemImage: "exclamationmark.circle") }
      }
      #if DEBUG
        Section {
          Text("Providers")
            .accessibilityIdentifier("settings.providers")
            .accessibilityValue(
              PieceRegistry.options.map { "\($0.key):\(registry.choice($0.key))" }.joined(
                separator: ","))
        }
      #endif
      if testingAvailable {
        Section {
          Button("Testing", systemImage: "wrench.and.screwdriver") {
            testing = true
            showTesting = true
          }.frame(minHeight: 44).accessibilityIdentifier("settings.testing")
        }
      }
    }
    .scrollContentBackground(.hidden).background(HexStyle.background)
    .navigationTitle("Settings")
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("settings.screen")
    .navigationBarBackButtonHidden(LaunchMode.current.isUITest)
    .toolbar {
      if LaunchMode.current.isUITest {
        ToolbarItem(placement: .topBarLeading) {
          Button("Back", systemImage: "chevron.left") { dismiss() }
            .accessibilityIdentifier("settings.back")
        }
      }
    }
    .toolbar(.visible, for: .navigationBar)
    .onAppear { token = APICredentials.writeToken }
    .onChange(of: token) { _, _ in saved = false }
    .sheet(isPresented: $showTesting) {
      PieceDebugMenu(registry: registry) { showTesting = false }
    }
  }
}
