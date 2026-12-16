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
  static let red = Color(red: 1, green: 0.31, blue: 0.31)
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
  @Environment(\.dismiss) private var dismiss
  @AppStorage("hex.selectedCapture") private var selected = ""
  private var columns: [GridItem] { Array(repeating: GridItem(.flexible(), spacing: 12), count: 2) }
  private var sections: [String] {
    var seen = Set<String>()
    return captures.map(\.group).filter { seen.insert($0).inserted }
  }
  private var live: String? {
    if captures.contains(where: { $0.id == selected && !$0.local.interrupted }) { return selected }
    return captures.first(where: { $0.isModel && !$0.local.interrupted })?.id
  }
  var body: some View {
    ScrollView {
      if unavailable {
        Button { Task { await reload() } } label: { Image(systemName: "arrow.clockwise").instrument() }
          .accessibilityLabel("Reload captures")
      } else if captures.isEmpty {
        Button { dismiss() } label: { Image(systemName: "viewfinder").font(.system(size: 60, weight: .light)) }
          .accessibilityLabel("Scan").accessibilityIdentifier("captures.empty").padding(.top, 160)
      }
      LazyVGrid(columns: columns, spacing: 12) {
        ForEach(sections, id: \.self) { key in
          Section {
            ForEach(captures.filter { $0.group == key }) { row in
              CaptureTile(registry: registry, capture: row, live: live == row.id,
                upload: queue.presentation(for: row.local, backgrounded: phase == .background))
            }
          } header: {
            Text(key).font(.subheadline.weight(.semibold)).foregroundStyle(HexStyle.muted)
              .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 14)
          }
        }
      }.padding(.horizontal, 16)
    }
    .background(HexStyle.background).foregroundStyle(HexStyle.text)
    .navigationBarBackButtonHidden().toolbar(.hidden, for: .navigationBar)
    .safeAreaInset(edge: .top, spacing: 0) { CapturePageHeader() }
    .refreshable { await reload() }
    .task(id: phase == .active ? queue.uploadRevision : nil) {
      if phase == .active { await reload() }
    }
  }
  private func reload() async {
    do {
      let root = CaptureRow.root
      let next = try await Task.detached(priority: .utility) {
        try LocalCapture.list(at: root).map(CaptureRow.init).sorted { $0.date > $1.date }
      }.value
      guard !Task.isCancelled else { return }
      captures = next
      unavailable = false
    } catch { unavailable = true }
  }
}

@MainActor private struct CaptureTile: View {
  let registry: PieceRegistry
  @State var capture: CaptureRow
  let live: Bool
  let upload: UploadPresentation
  @Environment(\.scenePhase) private var phase

  var body: some View {
    NavigationLink {
      CaptureDetailScreen(registry: registry, capture: capture)
    } label: {
      Rectangle().fill(HexStyle.panel).aspectRatio(0.79, contentMode: .fit)
        .overlay {
          if live && !LaunchMode.current.isUITest {
            ScanViewer(capture: capture.local, source: nil, embedded: true, poster: true)
              .allowsHitTesting(false).accessibilityHidden(true)
          } else { CaptureThumbnail(video: capture.video) }
        }
        .overlay {
          LinearGradient(colors: [.black.opacity(0.34), .clear, .black.opacity(0.75)],
            startPoint: .top, endPoint: .bottom)
        }
        .overlay(alignment: .top) {
          HStack {
            Image(systemName: capture.symbol)
            Spacer()
            if capture.local.isSimulated { Text("Simulated").font(.caption2.bold()) }
            if capture.local.interrupted { interruptedIcon }
            else { UploadIndicator(upload: upload) }
          }.padding(12)
        }
        .overlay(alignment: .bottom) {
          HStack(spacing: 5) {
            ModelRing(id: capture.id, interactive: false)
            CaptureQualityBadge(quality: CaptureQuality(phone: capture.local.phoneSplat != nil,
              cloud: capture.cloudReady), model: capture.isModel)
            Spacer(minLength: 0)
            ReconstructionStatus(capture: capture, compact: true)
          }.padding(10)
        }
        .clipShape(RoundedRectangle(cornerRadius: 23, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 23).stroke(live ? HexStyle.amber : .white.opacity(0.13)))
    }
    .buttonStyle(.plain).accessibilityElement(children: .contain)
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
    .task(id: phase == .active ? CaptureUploadQueue.shared.uploadRevision : nil) {
      guard phase == .active, !capture.local.interrupted else { return }
      while !Task.isCancelled {
        var next = capture
        await next.refresh(configuration: registry.configuration)
        guard !Task.isCancelled else { return }
        capture = next
        if LaunchMode.current.isUITest || capture.cloudReady || capture.local.upload?.uploadComplete != true { return }
        do { try await Task.sleep(for: .seconds(next.serverUnavailable ? 12 : 4)) } catch { return }
      }
    }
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
      Image(systemName: "square.grid.2x2").foregroundStyle(HexStyle.amber).accessibilityLabel("Captures")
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
  @State private var comparisons: [CaptureRow] = []
  @State private var comparing = false
  @State private var placing = false
  @AppStorage("hex.selectedCapture") private var selected = ""
  private var hasPhone: Bool { ModelQueue.shared.jobs[capture.id]?.phase == .ready }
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
        if capture.isModel {
          ScanViewer(capture: capture.local, source: nil, embedded: true)
            .frame(height: 330).clipShape(RoundedRectangle(cornerRadius: 26))
        } else if let player {
          VideoPlayer(player: player).frame(height: 300).clipShape(RoundedRectangle(cornerRadius: 26))
            .accessibilityLabel("Scan replay")
        } else { CaptureThumbnail(video: capture.video).frame(height: 300).clipped() }
        HStack(spacing: 18) {
          ModelRing(id: capture.id)
          if viewerSource != nil || hasPhone || FileManager.default.fileExists(
            atPath: ScanSidecars(capture: capture.local.directory).meshURL.path) {
            Button { viewing = true } label: {
              Image(systemName: viewerSource == nil ? "cube" : "cube.fill").instrument()
            }.accessibilityLabel("View 3D").accessibilityIdentifier("capture.viewer")
          }
          if !comparisons.isEmpty && hasPhone {
            Button { comparing = true } label: { Image(systemName: "rectangle.split.2x1").instrument() }
              .accessibilityLabel("Compare engines")
          }
          if let route = capture.route {
            NavigationLink { GlobeScreen(registry: registry, route: route) } label: {
              Image(systemName: "globe.americas").instrument()
            }.accessibilityLabel("Open on globe").accessibilityIdentifier("capture.openGlobe")
          }
        }
        if capture.local.canTrainSplat {
          Button { training = true } label: {
            Label(capture.local.phoneSplat == nil ? "Train on phone" : "View splat", systemImage: "sparkles")
              .font(.headline).frame(maxWidth: .infinity).frame(height: 56)
          }.buttonStyle(.borderedProminent).tint(HexStyle.teal)
            .accessibilityIdentifier(TrainingID.start)
        }

        ReconstructionStatus(capture: capture, compact: false)
        if capture.isModel && refining { ProgressView() }
        if capture.showRefine {
          Button {
            refineConfirmation = true
          } label: {
            HStack {
              Image(systemName: "cube")
              Image(systemName: capture.manifest?.enoughViews == false ? "circle.dotted" : "cloud")
              Text("≈ \(CaptureStatus.cloudRefineEstimatedCost)").monospacedDigit()
            }.frame(height: 44).padding(.horizontal, 14)
          }
          .buttonStyle(.borderedProminent).buttonBorderShape(.capsule).foregroundStyle(.black)
          .accessibilityLabel("Refine in cloud, estimated \(CaptureStatus.cloudRefineEstimatedCost)")
          .accessibilityIdentifier("capture.refine")
          .disabled(
            refining || capture.manifest?.enoughViews == false || !CaptureStatus.refineEnabled(
              upload: capture.local.upload, remote: capture.remote,
              unavailable: capture.serverUnavailable))
        }
        if refineFailed { Image(systemName: "exclamationmark.icloud").foregroundStyle(.red).accessibilityLabel("Refinement failed") }
        if capture.serverUnavailable {
          Button { connectionRetry += 1 } label: {
            Image(systemName: "wifi.exclamationmark").instrument()
          }.accessibilityLabel("Retry connection")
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
            .disabled(!queue.canDelete(capture.local) || ModelQueue.shared.active == capture.id)
        }
        if deleteFailed {
          if capture.isModel {
            Image(systemName: "exclamationmark.circle").foregroundStyle(.red).accessibilityLabel("Delete failed")
          } else { Label("Delete failed", systemImage: "exclamationmark.circle") }
        }
      }.padding(20)
    }
    .background(HexStyle.background).foregroundStyle(HexStyle.text)
    .labelStyle(.iconOnly)
    .navigationTitle(capture.name).navigationBarTitleDisplayMode(.inline)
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
            } else if queue.issues[capture.id] == "Location needed" {
              Button { placing = true } label: {
                Image(systemName: "location.slash").frame(width: 44, height: 44)
              }.accessibilityLabel("Select site")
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
    .sheet(isPresented: $placing) {
      CameraSitePicker(siteID: capture.details?.siteID, choose: { id, name in
        Task { await queue.enqueue(capture.local, siteName: name, siteID: id) }
      }, requireSite: true)
    }
    .fullScreenCover(isPresented: $comparing) {
      EngineComparison(first: capture.local, candidates: comparisons)
    }
    .fullScreenCover(isPresented: $training) {
      TrainingScreen(capture: capture.local, registry: registry) { training = false }
    }
    .alert(
      "Refine ≈ \(CaptureStatus.cloudRefineEstimatedCost)?", isPresented: $refineConfirmation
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
    }
    .confirmationDialog(
      "Delete local scan?", isPresented: $deleteConfirmation, titleVisibility: .visible
    ) {
      Button("Delete local scan", role: .destructive) {
        // An active uploader owns these files. Deletion is available once it stops.
        do {
          guard ModelQueue.shared.active != capture.id, queue.canDelete(capture.local) else { return }
          ModelQueue.shared.forget(capture.id)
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
    }
    .task {
      selected = capture.id
      if capture.isModel {
        let current = capture
        comparisons = await Task.detached {
          let rows = (try? LocalCapture.list(at: CaptureRow.root)) ?? []
          return rows.map(CaptureRow.init).filter {
            $0.isModel && !$0.local.interrupted && $0.details?.siteID == current.details?.siteID &&
              $0.symbol != current.symbol && ModelQueue.validModel(ScanSidecars(capture: $0.local.directory).model)
          }.sorted { abs($0.date.timeIntervalSince(current.date)) < abs($1.date.timeIntervalSince(current.date)) }
        }.value
      }
      if !LaunchMode.current.isUITest && !capture.local.interrupted && capture.local.hasVideo { player = AVPlayer(url: capture.video) }
    }
    .task(id: [connectionRetry, queue.uploadRevision]) {
      capture.serverUnavailable = false
      while !Task.isCancelled {
        var updated = capture
        await updated.refresh(configuration: registry.configuration)
        guard !Task.isCancelled else { return }
        capture = updated
        if LaunchMode.current.isUITest || capture.cloudReady { return }
        do { try await Task.sleep(for: .seconds(3)) } catch { return }
      }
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
      } else {
        Button { shareOptions = true } label: {
          Image(systemName: "square.and.arrow.up").frame(width: 44, height: 44)
        }.accessibilityLabel("Share")
        .popover(isPresented: $shareOptions) {
          HStack(spacing: 16) {
            ShareLink(item: capture.video) {
              Image(systemName: capture.video.pathExtension == "jpg" ? "photo" : "video")
                .frame(width: 44, height: 44)
            }.accessibilityLabel("Share")
            ShareLink(item: capture.local.directory) {
              Image(systemName: "folder").frame(width: 44, height: 44)
            }.accessibilityLabel("Share raw bundle")
            if hasPhone {
              ShareLink(item: ScanSidecars(capture: capture.local.directory).model) {
                Image(systemName: "cube").frame(width: 44, height: 44)
              }.accessibilityLabel("Share phone model")
            }
            if FileManager.default.fileExists(atPath: log.path) {
            ShareLink(item: log) {
              Image(systemName: "doc.text.magnifyingglass").frame(width: 44, height: 44)
            }.accessibilityLabel("Share diagnostics").accessibilityIdentifier("capture.diagnostics")
            }
          }.padding().presentationCompactAdaptation(.popover)
        }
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
        thumbnail = await CapturePreview.image(directory: video.deletingLastPathComponent())
      }
  }
}

@MainActor private struct EngineComparison: View {
  let first: LocalCapture
  let candidates: [CaptureRow]
  @State private var selection = 0
  @Environment(\.dismiss) private var dismiss
  var body: some View {
    VStack(spacing: 2) {
      ForEach([first] + candidates.dropFirst(selection).prefix(1).map(\.local)) { item in
        ScanViewer(capture: item, source: nil, embedded: true)
          .overlay(alignment: .topLeading) {
            HStack {
              Image(systemName: ModelQueue.shared.jobs[item.id]?.engine.symbol ?? "cube")
              Text(CaptureRow(item).date.formatted(date: .abbreviated, time: .shortened))
            }.font(.caption.monospacedDigit()).padding(12).background(.regularMaterial, in: Capsule()).padding()
          }.clipped()
      }
      if candidates.count > 1 {
        ScrollView(.horizontal, showsIndicators: false) {
          HStack(spacing: 10) {
            ForEach(candidates.indices, id: \.self) { index in
              Button { selection = index } label: {
                CaptureThumbnail(video: candidates[index].video)
                  .frame(width: 72, height: 56).clipShape(RoundedRectangle(cornerRadius: 12))
                  .overlay(RoundedRectangle(cornerRadius: 12).stroke(
                    selection == index ? HexStyle.amber : .clear, lineWidth: 2))
              }.accessibilityLabel(candidates[index].date.formatted())
                .accessibilityAddTraits(selection == index ? .isSelected : [])
            }
          }.padding(12)
        }.sensoryFeedback(.selection, trigger: selection)
      }
    }.overlay(alignment: .topTrailing) {
      Button { dismiss() } label: { Image(systemName: "xmark").instrument() }
        .accessibilityLabel("Close").padding()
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
    Image(systemName: "pause.circle")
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
        Image(systemName: "pause.circle")
          .font(.subheadline.monospacedDigit())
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
  var group: String {
    let dateLabel = date.formatted(date: .abbreviated, time: .omitted)
    return name == dateLabel ? dateLabel : "\(name)  ·  \(dateLabel)"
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
  @State private var native: CaptureRow?
  @State private var focus: GlobeRoute?
  @AppStorage("hex.selectedCapture") private var selected = ""
  @AppStorage("hex.testflight.debugEnabled") private var testing = false
  init(registry: PieceRegistry, route: GlobeRoute? = nil) {
    self.registry = registry
    self.route = route
  }
  private func open(_ value: GlobeRoute) {
    guard let id = value.scanID else { return }
    Task {
      let item = await Task.detached {
        (try? LocalCapture.list(at: CaptureRow.root))?.first {
          $0.upload?.captureID.flatMap(UUID.init(uuidString:)) == id || $0.cloudSplat?.scanID == id
        }
      }.value
      guard let item else { focus = value; return }
      selected = item.id
      var row = CaptureRow(item)
      await row.refresh(configuration: registry.configuration)
      native = row
    }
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
          route: focus ?? route, webBaseURL: registry.configuration.webBaseURL,
          onOpenScan: { value in open(value) },
          fixture: choice == "fake", uiTestMode: LaunchMode.current.isUITest
        )
        .overlay(alignment: .bottomLeading) {
          if choice == "fake" {
            Text("Simulated").font(.caption).padding(8)
              .background(.regularMaterial, in: Capsule()).padding(16)
          }
        }
      } else {
        Image(systemName: "wifi.exclamationmark").accessibilityLabel("Server unavailable")
          .overlay(alignment: .topLeading) {
            Button("Back", systemImage: "chevron.left") { dismiss() }.labelStyle(.iconOnly)
              .accessibilityIdentifier("globe.back")
          }
      }
    }
    .background(HexStyle.background)
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("globe.screen")
    .fullScreenCover(item: $native) { row in
      ScanViewer(capture: row.local, source: ViewerSource(capture: row.local,
        api: registry.configuration.apiRoot, remote: row.remote, fixture: LaunchMode.current.isUITest))
    }
    .navigationBarBackButtonHidden()
    .toolbar(.hidden, for: .navigationBar)
  }
}

@MainActor struct SettingsScreen: View {
  @Environment(\.dismiss) private var dismiss
  let registry: PieceRegistry
  @AppStorage("model.video") private var modelVideo = false
  @State private var token = ""
  @AppStorage(ModelEngine.key) private var engine = ModelEngine.triangles
  @State private var account = false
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
        HStack(spacing: 12) {
          ForEach(ModelEngine.allCases, id: \.self) { item in
            let available = ModelCapabilities.available(item)
            Button {
              engine = item
            } label: {
              ZStack(alignment: .bottomTrailing) {
                RoundedRectangle(cornerRadius: 20).fill(.thinMaterial)
                  .overlay {
                    Image(systemName: item == .triangles ? "triangle" : "viewfinder")
                      .font(.system(size: 42, weight: .light))
                      .overlay {
                        Image(systemName: item == .triangles ? "triangle.fill" : "square.grid.3x3.fill")
                          .font(.system(size: 15)).offset(y: item == .triangles ? 6 : 0)
                      }
                  }
                  .overlay(RoundedRectangle(cornerRadius: 20)
                    .stroke(engine == item ? HexStyle.amber : .white.opacity(0.14), lineWidth: 2))
                Image(systemName: !available ? "nosign" : engine == item ? "checkmark.circle.fill" : "circle")
                  .font(.caption).padding(10)
              }.frame(height: 112).foregroundStyle(engine == item ? HexStyle.amber : HexStyle.text)
            }.buttonStyle(.plain).disabled(!available)
              .accessibilityLabel(item == .triangles ? "Guided triangles" : "Apple area")
              .accessibilityValue(available ? "" : "Unsupported on this device")
              .accessibilityAddTraits(engine == item ? .isSelected : [])
              .accessibilityIdentifier("engine.\(item.rawValue)")
          }
        }.sensoryFeedback(.selection, trigger: engine)
        if engine == .triangles {
          Toggle(isOn: $modelVideo) { Image(systemName: "video").accessibilityLabel("Record model video") }
            .accessibilityIdentifier("model.video")
        }
      }
      Section { LiveSplatSettingsRow(preference: registry.liveSplatPreference) }
      Section {
        Button { account.toggle() } label: {
          HStack {
            Image(systemName: "key")
            Spacer()
            Image(systemName: account ? "chevron.up" : "chevron.down")
          }.frame(minHeight: 44)
        }.accessibilityLabel("Account").accessibilityIdentifier("settings.account")
        if account {
        SecureField("Token", text: $token)
          .focused($editingToken).submitLabel(.done).onSubmit { editingToken = false }
          .textContentType(.password).textInputAutocapitalization(.never).autocorrectionDisabled()
          .accessibilityIdentifier("settings.token")
        Button {
          editingToken = false
          do {
            try APICredentials.setWriteToken(token)
            saved = true
            saveFailed = false
            Task { await CaptureUploadQueue.shared.resumeQueued() }
          } catch { saveFailed = true }
        } label: {
          Image(systemName: saved ? "checkmark.circle.fill" : saveFailed ? "key.slash" : "arrow.right.circle")
            .foregroundStyle(saveFailed ? Color.red : saved ? HexStyle.teal : HexStyle.amber)
            .frame(maxWidth: .infinity, minHeight: 44)
        }.accessibilityLabel(saved ? "Saved" : "Sign in").accessibilityIdentifier("settings.signIn")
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
        }
      }
      #if DEBUG
        Section {
          Image(systemName: "server.rack").accessibilityLabel("Server")
            .accessibilityValue(registry.configuration.baseURL?.absoluteString ?? "")
            .accessibilityIdentifier("settings.server")
          Image(systemName: "switch.2").accessibilityLabel("Providers")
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
    .navigationTitle("")
    .navigationBarTitleDisplayMode(.inline)
    .labelStyle(.iconOnly)
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("settings.screen")
    .navigationBarBackButtonHidden()
    .toolbar {
      ToolbarItem(placement: .topBarLeading) {
          Button("Back", systemImage: "chevron.left") { dismiss() }
            .accessibilityIdentifier("settings.back")
      }
    }
    .toolbar(.visible, for: .navigationBar)
    .onAppear { token = APICredentials.writeToken }
    .onChange(of: token) { _, _ in saved = false }
    .sheet(isPresented: $showTesting) {
      PieceDebugMenu(registry: registry) {
        registry.defaults.set(UUID().uuidString, forKey: "hex.camera.revision")
        showTesting = false
      }
    }
  }
}
