import AVFoundation
import AVKit
import Capture
import Foundation
import Globe
import LiveSplat
import LiveLink
import SwiftUI
import UIKit
import Upload

@MainActor struct HomeScreen: View {
  @State private var registry = PieceRegistry()
  var body: some View {
    CameraHost(registry: registry)
      .tint(HexStyle.amber)
      .preferredColorScheme(.dark)
  }
}

enum UIFixtureLaunch {
  static var active: Bool { LaunchMode.current.usesFixtureProviders }
}

/// Shared with the hidden benchmark screen, so not file-private.
enum HexStyle {
  static let red = Color(red: 1, green: 77 / 255, blue: 77 / 255)
  static let background = Color(red: 13 / 255, green: 21 / 255, blue: 23 / 255)
  static let panel = Color(red: 20 / 255, green: 32 / 255, blue: 35 / 255)
  static let text = Color.white
  static let muted = Color(red: 159 / 255, green: 176 / 255, blue: 172 / 255)
  static let teal = Color(red: 63 / 255, green: 208 / 255, blue: 201 / 255)
  static let amber = Color(red: 1, green: 181 / 255, blue: 71 / 255)
}

@MainActor private var interruptedIcon: some View {
  Image(systemName: "exclamationmark.circle.fill").foregroundStyle(HexStyle.red)
    .accessibilityLabel("Incomplete local scan").accessibilityIdentifier("capture.interrupted")
}

@MainActor struct CapturesScreen: View {
  let registry: PieceRegistry
  var initialScan: String? = nil
  var canScan = true
  let scan: (ScanTarget?) -> Void
  /// Places as the app's home: Settings and pairing take Back's and Map's places.
  var home = false
  var settings: (() -> Void)? = nil
  var pair: (() -> Void)? = nil
  @State private var places: [ScanPlace] = []
  @State private var history: [PhoneScan] = []
  @State private var reading = UUID()
  @State private var selected: ScanPlace.ID?
  @State private var activeScenes: Set<UUID> = []
  @State private var unavailable = false
  @State private var loaded = false
  @State private var revision = 0
  @State private var reloading = false
  @State private var reloadAgain = false
  @Environment(\.scenePhase) private var phase
  @Environment(\.dismiss) private var dismiss
  private var columns: [GridItem] { Array(repeating: GridItem(.flexible(), spacing: 14), count: 2) }
  private func live(_ place: ScanPlace) -> Bool {
    guard case .scene(let id) = place.id else { return false }
    if LaunchMode.current.showBuild { return place.name == "Living room" }
    return activeScenes.contains(id) || RoomActivity.shared.liveScene == id
  }

  var body: some View {
    Group {
      if let selected, let place = places.first(where: { $0.id == selected }) {
        PlaceDetailScreen(registry: registry, place: place, live: live(place), canScan: canScan,
          back: { self.selected = nil }, scan: { scan(place.target) })
          .id(place.latest?.id ?? place.server.first?.id)
      } else {
        library
      }
    }
    .background(HexStyle.background.ignoresSafeArea()).foregroundStyle(.white)
    .toolbar(.hidden, for: .navigationBar).statusBarHidden()
    // Upload progress bumps the revision often; restarting a structured task on each bump
    // cancelled the first read before it showed anything, so Places opened empty.
    .task(id: phase == .active) {
      if phase == .active { await reload() }
    }
    .onChange(of: CaptureUploadQueue.shared.uploadRevision) { _, _ in
      guard phase == .active else { return }
      // Coalesce: one read at a time, and one more after it if uploads moved meanwhile.
      if reloading { reloadAgain = true; return }
      Task {
        reloading = true
        repeat {
          reloadAgain = false
          await reload()
        } while reloadAgain
        reloading = false
      }
    }
    .task(id: phase == .active ? revision : nil) {
      guard phase == .active, !LaunchMode.current.isUITest else { return }
      // Serialize older catalog reads and stop polling as soon as all builds finish.
      while !Task.isCancelled {
        let pending = places.flatMap(\.olderBuilds)
        if pending.isEmpty { return }
        for var row in pending {
          await row.refresh(configuration: registry.configuration)
          guard !Task.isCancelled else { return }
          if let index = places.firstIndex(where: { $0.id == row.placeID }) {
            places[index].refreshOlder(row)
          }
        }
        do { try await Task.sleep(for: .seconds(12)) } catch { return }
      }
    }
    .task(id: phase) {
      guard phase == .active else { return }
      if LaunchMode.current.isUITest { return }
      let config = registry.configuration
      guard config.sceneRoot != nil else { return }
      while !Task.isCancelled {
        do {
          let active = try await SceneHTTP.active(configuration: config)
          guard !Task.isCancelled else { return }
          activeScenes = active
        } catch { activeScenes = [] }
        do { try await Task.sleep(for: .seconds(12)) } catch { return }
      }
    }
  }

  private var library: some View {
    VStack(spacing: 20) {
      HStack {
        if home {
          Button { settings?() } label: { RoundIcon(symbol: "gearshape", solid: true, size: 17) }
            .accessibilityLabel("Settings").accessibilityIdentifier("home.settings")
        } else {
          Button { dismiss() } label: { RoundIcon(symbol: "chevron.left", solid: true, size: 15) }
            .accessibilityLabel("Camera").accessibilityIdentifier("captures.back")
        }
        Spacer()
        Text("Places").placeTitle(22)
        Spacer()
        if home {
          Button { pair?() } label: { TextPill(title: "Pair device") }
            .accessibilityIdentifier("places.pair")
        } else {
          NavigationLink { GlobeScreen(registry: registry) } label: {
            RoundIcon(symbol: "map", solid: true)
          }.accessibilityLabel("Map").accessibilityIdentifier("places.map")
        }
      }.padding(.horizontal, 20)
      ScrollView {
        VStack(spacing: 14) {
          if unavailable {
            Button { Task { await reload() } } label: { RoundIcon(symbol: "arrow.clockwise") }
              .accessibilityLabel("Reload captures")
          }
          if !loaded && places.isEmpty && !unavailable {
            ProgressView().tint(.white).frame(maxWidth: .infinity, minHeight: 230)
              .accessibilityIdentifier("places.loading")
          }
          if let hero = places.first {
            PlaceTile(registry: registry, place: hero, hero: true, live: live(hero)) {
              selected = hero.id
            }.id(hero.latest?.id ?? hero.server.first?.id).accessibilityIdentifier("places.hero")
          }
          LazyVGrid(columns: columns, spacing: 14) {
            ForEach(places.dropFirst()) { place in
              PlaceTile(registry: registry, place: place, hero: false, live: live(place)) {
                selected = place.id
              }
            }
            Button { scan(nil) } label: {
              RoundedRectangle(cornerRadius: 24)
                .strokeBorder(.white.opacity(0.22), style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                .frame(height: 200).overlay {
                  if home {
                    Label("New place", systemImage: "plus").font(.inter(16, .medium)).labelStyle(.titleAndIcon)
                  } else { RecordMark(size: 46) }
                }.contentShape(Rectangle())
            }.accessibilityLabel(home ? "New place" : "New scan").accessibilityIdentifier("places.new")
              .disabled(!canScan)
          }
        }.padding(.horizontal, 16).padding(.bottom, 40)
      }.scrollIndicators(.hidden).refreshable { await reload() }
    }.padding(.top, 58).ignoresSafeArea().buttonStyle(.plain)
      .overlay(alignment: .topLeading) {
        if places.contains(where: \.simulated) {
          SimulatedTag().padding(.leading, 20).padding(.top, 22).ignoresSafeArea()
        }
      }
  }

  private func reload() async {
    let read = UUID()
    reading = read
    do {
      #if DEBUG
        if LaunchMode.current.showBuild {
          try await FixtureCaptureRecording.BoardHistory.shared.waitUntilReady()
        }
      #endif
      let root = CaptureRow.root
      let base = root.deletingLastPathComponent()
      // The last known places come from one small file, before any scan is read.
      if history.isEmpty && !LaunchMode.current.isUITest {
        let configuration = registry.configuration
        history = await Task.detached(priority: .userInitiated) {
          PhoneHistoryCache.load(in: base, for: configuration)
        }.value
        if places.isEmpty { places = ScanPlace.grouped([], history: history) }
      }
      var next = try await Task.detached(priority: .userInitiated) {
        try CaptureInventory.list(at: root, forPlaces: true).map(CaptureRow.init)
      }.value
      // A newer read replaces this one, but never at the cost of an empty screen.
      guard !loaded || (!Task.isCancelled && reading == read) else { return }
      if LaunchMode.current.showBuild {
        for index in next.indices { await next[index].refresh(configuration: registry.configuration) }
      }
      ModelQueue.shared.restore(next.map(\.local))
      // Display local evidence and the last known device history immediately,
      // including while the API is cold or offline.
      places = history.isEmpty ? ScanPlace.grouped(next) : ScanPlace.grouped(next, history: history)
      revision += 1
      if !loaded, let initialScan {
        selected = places.first { $0.scans.contains { $0.id == initialScan } }?.id
      }
      loaded = true
      unavailable = false
      guard !LaunchMode.current.isUITest,
        let remote = try? await PhoneHistory.fetch(configuration: registry.configuration, local: next),
        !Task.isCancelled, reading == read else { return }
      let openID = places.first { $0.id == selected }?.latest?.id
      history = remote
      let configuration = registry.configuration
      Task.detached(priority: .utility) { PhoneHistoryCache.save(remote, in: base, for: configuration) }
      places = ScanPlace.grouped(next, history: remote)
      if let openID { selected = places.first { $0.scans.contains { $0.id == openID } }?.id }
      revision += 1
    } catch { if reading == read { unavailable = true } }
  }
}

@MainActor private struct PlaceTile: View {
  let registry: PieceRegistry
  let place: ScanPlace
  let hero: Bool
  let live: Bool
  let open: () -> Void
  @Environment(\.scenePhase) private var phase
  @State private var refreshed: CaptureRow?
  private var latest: CaptureRow? { refreshed?.id == place.latest?.id ? refreshed ?? place.latest : place.latest }
  private var building: Double? {
    for item in place.scans {
      let row = item.id == latest?.id ? (latest ?? item) : item
      if let fraction = BuildState(capture: row, job: ModelQueue.shared.jobs[row.id]).progress {
        return fraction
      }
    }
    return nil
  }
  private var count: some View {
    let count = place.scans.count + place.server.count
    return Text("\(count) \(count == 1 ? "scan" : "scans")")
      .font(.counter(hero ? 13 : 12)).foregroundStyle(HexStyle.soft).fixedSize()
  }

  var body: some View {
    Button(action: open) {
      Rectangle().fill(HexStyle.panel).frame(height: hero ? 230 : 200)
        .overlay {
          if let latest, !latest.local.quarantined || latest.saving {
            CaptureThumbnail(video: latest.video, cache: !latest.saving)
          }
          else if latest == nil { Image(systemName: "icloud").foregroundStyle(HexStyle.muted) }
        }
        .overlay {
          LinearGradient(stops: [.init(color: .clear, location: 0.45),
            .init(color: HexStyle.shade.opacity(0.85), location: 1)],
            startPoint: .top, endPoint: .bottom)
        }
        .overlay(alignment: .topLeading) {
          if live { LiveBadge(compact: true).padding(14) }
        }
        .overlay(alignment: .topTrailing) {
          if latest?.saving == true {
            StatusWord(text: "Saving", tint: HexStyle.amber).padding(12)
          } else if let building {
            StatusWord(text: "Building", tint: HexStyle.amber).padding(12)
              .accessibilityValue(String(Int(building * 100)) + "%")
          } else if latest?.local.interrupted == true { interruptedIcon.padding(14) }
        }
        .overlay(alignment: .bottomLeading) {
          if hero {
            HStack(alignment: .bottom) {
              Text(place.name).placeTitle(24)
              Spacer(minLength: 4)
              count
            }.padding(.horizontal, 18).padding(.bottom, 16)
          } else {
            VStack(alignment: .leading, spacing: 2) {
              Text(place.name).placeTitle(17)
              count
            }.padding(.horizontal, 14).padding(.bottom, 12)
          }
        }
        .clipShape(RoundedRectangle(cornerRadius: hero ? 26 : 24))
    }
    .contextMenu { if let latest { ScanShares(row: latest, registry: registry) } }
    .task(id: phase == .active ? CaptureUploadQueue.shared.uploadRevision : nil) {
      guard phase == .active, var capture = place.latest, !capture.local.interrupted else { return }
      while !Task.isCancelled {
        await capture.refresh(configuration: registry.configuration)
        guard !Task.isCancelled else { return }
        refreshed = capture
        if LaunchMode.current.isUITest || capture.cloudReady || capture.local.upload?.uploadComplete != true { return }
        do { try await Task.sleep(for: .seconds(capture.serverUnavailable ? 12 : 4)) } catch { return }
      }
    }
  }
}

private struct StatusWord: View {
  let text: String
  let tint: Color
  var body: some View {
    Text(text).font(.counter(12)).foregroundStyle(tint)
      .padding(.horizontal, 10).frame(minHeight: 26).cameraGlass(0.7)
  }
}

private struct ScanShares: View {
  @AppStorage(CameraExtras.scanTools) private var scanTools = false
  let row: CaptureRow
  let registry: PieceRegistry
  var body: some View {
    if scanTools, let record = row.local.phoneSplat {
      ShareLink(item: record.url(for: row.local)) { Image(systemName: "iphone") }
        .accessibilityLabel("Phone PLY").accessibilityIdentifier(TrainingID.share)
    }
    if let url = row.local.cloudSplat?.shareURL(webBaseURL: registry.configuration.webBaseURL) {
      ShareLink(item: url) { Image(systemName: "cloud") }
        .accessibilityLabel("Cloud scan").accessibilityIdentifier(TrainingID.shareCloud)
    }
  }
}

@MainActor private struct PlaceDetailScreen: View {
  let registry: PieceRegistry
  let place: ScanPlace
  let live: Bool
  let canScan: Bool
  let back: () -> Void
  let scan: () -> Void
  @State private var mesh: Bool?
  @State private var refreshed: CaptureRow?
  @AppStorage(CameraExtras.scanTools) private var scanTools = false
  @Environment(\.scenePhase) private var phase
  private var capture: CaptureRow? { refreshed ?? place.latest }
  private var source: ViewerSource? {
    guard let capture else { return nil }
    return ViewerSource(capture: capture.local, api: registry.configuration.apiRoot,
      remote: capture.remote, fixture: LaunchMode.current.isUITest)
  }
  private var splat: CaptureRow? {
    place.scans.first { row in
      !row.isModel && (row.local.phoneSplat != nil || row.cloudReady ||
        (row.id == capture?.id && source?.format == .splat))
    }
  }
  private var showMesh: Bool { mesh ?? (splat == nil) }

  var body: some View {
    VStack(spacing: 0) {
      ScrollView {
        VStack(spacing: 0) {
          hero
          ForEach(place.timeline) { entry in
            switch entry {
            case .local(let row):
              timeline(row.id == capture?.id ? (capture ?? row) : row)
            case .server(let visit):
              HStack(spacing: 14) {
                Image(systemName: "icloud")
                Text(visit.startedAt.formatted(date: .abbreviated, time: .shortened))
                Spacer()
                Text("Cloud")
              }.font(.inter(15)).padding(20).foregroundStyle(HexStyle.muted)
            }
          }
        }
      }.scrollIndicators(.hidden)
      PlaceScanButton(scan: scan).disabled(!canScan)
    }.ignoresSafeArea().buttonStyle(.plain)
      .task(id: phase == .active ? CaptureUploadQueue.shared.uploadRevision : nil) {
        guard phase == .active, var row = place.latest, !row.local.interrupted else { return }
        while !Task.isCancelled {
          await row.refresh(configuration: registry.configuration)
          guard !Task.isCancelled else { return }
          refreshed = row
          if LaunchMode.current.isUITest || row.cloudReady || row.local.upload?.uploadComplete != true { return }
          do { try await Task.sleep(for: .seconds(4)) } catch { return }
        }
      }
  }

  private var hero: some View {
    HexStyle.panel.frame(height: 470)
      .overlay { viewer }
      .clipped()
      .overlay {
        LinearGradient(stops: [
          .init(color: HexStyle.shade.opacity(0.65), location: 0),
          .init(color: .clear, location: 0.3), .init(color: .clear, location: 0.7),
          .init(color: HexStyle.background, location: 1)
        ], startPoint: .top, endPoint: .bottom).allowsHitTesting(false)
      }
      .overlay(alignment: .top) {
        HStack(spacing: 8) {
          Button(action: back) { RoundIcon(symbol: "chevron.left", solid: true, size: 15) }
            .accessibilityLabel("Places").accessibilityIdentifier("place.back")
          Spacer(minLength: 0)
          if capture != nil { ScanModePill(mesh: Binding(get: { showMesh }, set: { mesh = $0 }), compact: true) }
          Spacer(minLength: 0)
          if let capture, !capture.local.interrupted {
            ShareLink(item: shareItem(capture)) { RoundIcon(symbol: "square.and.arrow.up") }
              .accessibilityLabel("Share").accessibilityIdentifier("place.share")
          } else { Color.clear.frame(width: 44, height: 44) }
        }.padding(.horizontal, 20).padding(.top, 58)
      }
      .overlay(alignment: .bottom) {
        HStack(alignment: .bottom) {
          Text(place.name).placeTitle(28)
          Spacer()
          if live { LiveBadge(compact: true) }
        }.padding(.horizontal, 20).padding(.bottom, 36)
      }
      .overlay(alignment: .top) {
        if place.simulated {
          SimulatedTag().padding(.top, 112)
        }
      }
  }

  @ViewBuilder private var viewer: some View {
    if let capture { localViewer(capture) }
    else { Image(systemName: "icloud").font(.largeTitle).foregroundStyle(HexStyle.muted) }
  }

  @ViewBuilder private func localViewer(_ capture: CaptureRow) -> some View {
    let row = showMesh ? capture : (splat ?? capture)
    if row.saving { CaptureThumbnail(video: row.video, cache: false) }
    else if row.local.quarantined { interruptedIcon }
    else if ModelQueue.shared.active != nil { CaptureThumbnail(video: row.video) }
    else {
      let remote = row.id == capture.id ? source : ViewerSource(capture: row.local,
        api: registry.configuration.apiRoot, remote: row.remote, fixture: LaunchMode.current.isUITest)
      let selected = showMesh && remote?.format == .splat ? nil : remote
      ScanViewer(capture: row.local, source: selected, embedded: true, preferSplat: !showMesh)
        .id(row.id + (showMesh ? "-mesh" : "-splat"))
    }
  }

  private func shareItem(_ capture: CaptureRow) -> URL {
    if let url = capture.local.cloudSplat?.shareURL(webBaseURL: registry.configuration.webBaseURL) { return url }
    if scanTools, let result = capture.local.phoneSplat { return result.url(for: capture.local) }
    if ModelQueue.shared.jobs[capture.id]?.phase == .ready {
      return ScanSidecars(capture: capture.local.directory).model
    }
    if capture.local.freed {
      return ScanSidecars(capture: capture.local.directory).directory.appendingPathComponent("poster.jpg")
    }
    return capture.video
  }

  private func timeline(_ row: CaptureRow) -> some View {
    let latest = row.id == capture?.id
    let duration = CapturePhase.time(row.details?.duration ?? 0)
    let date = Calendar.current.isDateInToday(row.date) ? "Today" : row.date.formatted(.dateTime.month(.abbreviated).day())
    return NavigationLink {
      CaptureDetailScreen(registry: registry, capture: row)
    } label: {
      HStack(spacing: 14) {
        Circle().fill(latest ? HexStyle.teal : .white.opacity(0.3)).frame(width: 10, height: 10)
        HexStyle.panel.frame(width: 64, height: 48)
          .overlay {
            if row.saving { CaptureThumbnail(video: row.video, cache: false) }
            else if row.local.quarantined { interruptedIcon }
            else { CaptureThumbnail(video: row.video) }
          }
          .clipShape(RoundedRectangle(cornerRadius: 12))
        VStack(alignment: .leading, spacing: 2) {
          Text(date).font(.inter(15))
          Text(duration)
            .font(.counter(12)).foregroundStyle(HexStyle.muted)
        }
        Spacer(minLength: 0)
        switch BuildState(capture: row, job: ModelQueue.shared.jobs[row.id]) {
        case .saving: Text("Saving").font(.counter(12)).foregroundStyle(HexStyle.amber)
        case .running(let value):
          Text("Building").font(.counter(12)).foregroundStyle(HexStyle.amber)
            .accessibilityValue(String(Int(value * 100)) + "%")
        case .ready: Text("Ready").font(.counter(12)).foregroundStyle(HexStyle.teal)
        case .failed: Text("Failed").font(.counter(12)).foregroundStyle(HexStyle.red)
        case .pending: UploadIndicator(upload: CaptureUploadQueue.shared.presentation(for: row.local,
          backgrounded: phase == .background))
        }
      }.padding(.vertical, 12).contentShape(Rectangle())
        .overlay(alignment: .bottom) { Color.white.opacity(0.06).frame(height: 1) }
        .padding(.horizontal, 20)
    }.accessibilityElement(children: .contain).accessibilityIdentifier("capture.row.\(row.id)")
      .contextMenu { ScanShares(row: row, registry: registry) }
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

@MainActor private struct CaptureDetailScreen: View {
  @AppStorage(CameraExtras.scanTools) private var scanTools = false
  let registry: PieceRegistry
  @State var capture: CaptureRow
  @State private var player: AVPlayer?
  @State private var deleteConfirmation = false
  @State private var deleted = false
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
        if capture.saving {
          CaptureThumbnail(video: capture.video, cache: false).frame(height: 300).clipped()
        } else if capture.local.quarantined {
          interruptedIcon.font(.largeTitle).frame(height: 180)
        } else if capture.isModel {
          CaptureThumbnail(video: capture.video)
            .frame(height: 330).clipShape(RoundedRectangle(cornerRadius: 26))
        } else if let player {
          VideoPlayer(player: player).frame(height: 300).clipShape(RoundedRectangle(cornerRadius: 26))
            .accessibilityLabel("Scan replay")
        } else { CaptureThumbnail(video: capture.video).frame(height: 300).clipped() }
        HStack(spacing: 18) {
          if scanTools, !capture.local.quarantined, capture.isModel, ModelQueue.shared.enabled,
            ModelQueue.shared.jobs[capture.id] == nil, !capture.local.freed, capture.manifest != nil || capture.local.frozenArea {
            Button {
              if let manifest = capture.manifest {
                ModelQueue.shared.enqueue(capture.local.directory, summary: manifest)
              } else { ModelQueue.shared.enqueueFrozen(capture.local) }
            } label: { Image(systemName: "cube").instrument() }
              .accessibilityLabel("Build phone model")
          } else if !capture.local.quarantined { ModelRing(id: capture.id) }
          if viewerSource != nil || hasPhone || FileManager.default.fileExists(
            atPath: ScanSidecars(capture: capture.local.directory).meshURL.path) {
            Button { viewing = true } label: {
              Label("View 3D", systemImage: "cube").font(.headline).frame(maxWidth: .infinity, minHeight: 56)
                .labelStyle(.titleAndIcon)
            }.buttonStyle(.borderedProminent).tint(HexStyle.teal).foregroundStyle(HexStyle.background)
              .accessibilityIdentifier("capture.viewer")
              .disabled(ModelQueue.shared.active != nil)
          }
          if scanTools && !comparisons.isEmpty && hasPhone {
            Button { comparing = true } label: { Image(systemName: "rectangle.split.2x1").instrument() }
              .accessibilityLabel("Compare engines").disabled(ModelQueue.shared.active != nil)
          }
          if scanTools, let route = capture.route {
            NavigationLink { GlobeScreen(registry: registry, route: route) } label: {
              Image(systemName: "globe.americas").instrument()
            }.accessibilityLabel("Open on globe").accessibilityIdentifier("capture.openGlobe")
          }
        }
        if scanTools, capture.local.canTrainSplat {
          Button { training = true } label: {
            Label(capture.local.phoneSplat == nil ? "Train on phone" : "View splat", systemImage: "sparkles")
              .labelStyle(.titleAndIcon)
              .font(.headline).frame(maxWidth: .infinity).frame(height: 56)
          }.buttonStyle(.borderedProminent).tint(HexStyle.teal)
            .accessibilityIdentifier(TrainingID.start)
        }

        if capture.local.isSimulated { SimulatedTag() }
        if scanTools {
          CaptureQualityBadge(quality: CaptureQuality(phone: capture.local.phoneSplat != nil,
            cloud: capture.cloudReady), model: capture.isModel)
        }
        ReconstructionStatus(capture: capture, compact: false)
        if capture.isModel && refining { ProgressView() }
        if scanTools, capture.showRefine {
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
        if refineFailed { Image(systemName: "exclamationmark.icloud").foregroundStyle(HexStyle.muted).accessibilityLabel("Refinement failed") }
        if capture.serverUnavailable {
          Button { connectionRetry += 1 } label: {
            Image(systemName: "wifi.exclamationmark").instrument()
          }.accessibilityLabel("Retry connection")
        }
        if scanTools, !capture.isModel,
          let url = capture.local.cloudSplat?.shareURL(webBaseURL: registry.configuration.webBaseURL) {
          ShareLink(item: url) { Image(systemName: "cloud") }
            .accessibilityLabel("Share cloud scan")
            .frame(minHeight: 48).accessibilityIdentifier(TrainingID.shareCloud)
        }
        HStack(spacing: 32) {
          if canShare { share }
          Button(role: .destructive) {
            deleteConfirmation = true
          } label: {
            Label("Delete", systemImage: "trash").labelStyle(.titleAndIcon).foregroundStyle(HexStyle.red)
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
          if capture.saving { Text("Saving") }
          else if capture.local.interrupted { interruptedIcon }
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
                Task { await queue.enqueue(capture.local, manual: true) }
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
        Task { await queue.enqueue(capture.local, siteName: name, siteID: id, manual: true) }
      }, requireSite: true)
    }
    .fullScreenCover(isPresented: $comparing) {
      EngineComparison(first: capture.local, candidates: comparisons)
    }
    .fullScreenCover(isPresented: $training) {
      TrainingScreen(capture: capture.local, registry: registry) { training = false }
    }
    .sheet(isPresented: $refineConfirmation) {
      ScanConfirmation(action: .refine) {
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
      }
    }
    .sheet(isPresented: $deleteConfirmation, onDismiss: { if deleted { dismiss() } }) {
      ScanConfirmation(action: .delete) {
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
          try VideoRecovery(directory: capture.local.directory).removeEvidence()
          try FileManager.default.removeItem(at: capture.local.directory)
          deleted = true
        } catch { deleteFailed = true }
      }
    }
    .task {
      guard !capture.local.quarantined else { return }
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
      if !capture.isModel && !LaunchMode.current.isUITest && !capture.local.interrupted && capture.local.hasVideo { player = AVPlayer(url: capture.video) }
    }
    .task(id: [connectionRetry, queue.uploadRevision]) {
      guard !capture.local.interrupted else { return }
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

  // A freed scan has no video here, so it shares its web link.
  private var webLink: URL? {
    capture.local.freed ? capture.local.cloudSplat?.shareURL(webBaseURL: registry.configuration.webBaseURL) : nil
  }
  private var canShare: Bool {
    guard capture.local.freed else { return !capture.local.interrupted || scanTools }
    return webLink != nil || hasPhone
      || FileManager.default.fileExists(atPath: UploadDiagnostics.file(in: capture.local.uploadDirectory).path)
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
          Label("Share", systemImage: "square.and.arrow.up").labelStyle(.titleAndIcon).frame(minHeight: 44)
        }
        .popover(isPresented: $shareOptions) {
          HStack(spacing: 16) {
            if !capture.local.freed {
              ShareLink(item: capture.video) {
                Image(systemName: capture.video.pathExtension == "jpg" ? "photo" : "video")
                  .frame(width: 44, height: 44)
              }.accessibilityLabel("Share")
            }
            if let webLink {
              ShareLink(item: webLink) { Image(systemName: "cloud").frame(width: 44, height: 44) }
                .accessibilityLabel("Share")
            }
            if scanTools, !capture.local.freed {
              ShareLink(item: capture.local.directory) {
                Image(systemName: "folder").frame(width: 44, height: 44)
              }.accessibilityLabel("Share raw bundle")
            }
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

@MainActor struct CaptureThumbnail: View {
  let video: URL
  var cache = true
  @State private var thumbnail: UIImage?
  var body: some View {
    ZStack {
      HexStyle.panel
      if let thumbnail {
        Color.clear.overlay { Image(uiImage: thumbnail).resizable().scaledToFill() }
      } else {
        Image(systemName: "video").foregroundStyle(HexStyle.muted)
      }
    }.clipped().accessibilityHidden(true)
      .task(id: video) {
        thumbnail = nil
        thumbnail = await CapturePreview.image(directory: video.deletingLastPathComponent(), cache: cache)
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
        Image(systemName: "exclamationmark.icloud").foregroundStyle(HexStyle.muted)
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
  @AppStorage(ModelEngine.key) private var engineName = ModelEngine.triangles.rawValue
  private var engine: ModelEngine { ModelEngine.resolve(engineName) }
  @State private var account = false
  @State private var saved = false
  @State private var saveFailed = false
  @FocusState private var editingToken: Bool
  @State private var showTesting = false
  @AppStorage("hex.testflight.debugEnabled") private var testing = false
  private var testingAvailable: Bool {
    #if DEBUG
      true
    #else
      Bundle.main.appStoreReceiptURL?.lastPathComponent == "sandboxReceipt"
    #endif
  }
  private var credentials: some View {
    VStack(spacing: 4) {
      SecureField("Token", text: $token)
        .frame(minHeight: 44)
        .focused($editingToken).submitLabel(.done).onSubmit { editingToken = false }
        .textContentType(.password).textInputAutocapitalization(.never).autocorrectionDisabled()
        .accessibilityIdentifier("settings.token")
      Button {
        editingToken = false
        do {
          try APICredentials.setWriteToken(token)
          saved = true
          saveFailed = false
          Task { await CaptureUploadQueue.shared.resumeQueued(models: .shared) }
        } catch { saveFailed = true }
      } label: {
        Image(systemName: saved ? "checkmark.circle.fill" : saveFailed ? "key.slash" : "arrow.right.circle")
          .foregroundStyle(saveFailed ? HexStyle.muted : saved ? HexStyle.teal : HexStyle.amber)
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

  private let scanFromStorage: ((ScanTarget?) -> Void)?
  @ObservedObject private var splat: LiveSplatPreference
  @AppStorage(ScanPreferences.quality) private var qualityName = ScanQuality.fast.rawValue
  @AppStorage(ScanPreferences.improve) private var improving = false
  @AppStorage(ScanPreferences.stream) private var stream = true
  @AppStorage(ScanPreferences.cellularUploads) private var cellularUploads = false
  @AppStorage(ScanPreferences.join) private var join = true
  @AppStorage(ScanPreferences.voice) private var voice = false
  @AppStorage(CameraExtras.mode) private var modeSwitch = false
  @State private var diagnostics = false
  @AppStorage(CameraExtras.advancedSettings) private var advanced = false
  @State private var storage = ""
  @State private var showStorage = false

  init(registry: PieceRegistry, scanFromStorage: ((ScanTarget?) -> Void)? = nil) {
    self.scanFromStorage = scanFromStorage
    self.registry = registry
    _splat = ObservedObject(wrappedValue: registry.liveSplatPreference)
  }

  private func group<Content: View>(@ViewBuilder content: () -> Content) -> some View {
    VStack(spacing: 0, content: content)
      .background(HexStyle.panel).clipShape(RoundedRectangle(cornerRadius: 20))
  }

  private var divider: some View { Color.white.opacity(0.05).frame(height: 1) }

  private func row(_ name: String, _ symbol: String, _ tint: Color, value: String = "",
    chevron: Bool = true) -> some View {
    HStack(spacing: 12) {
      Image(systemName: symbol).font(.system(size: 15, weight: .medium))
        .frame(width: 30, height: 30).foregroundStyle(HexStyle.background)
        .background(tint, in: RoundedRectangle(cornerRadius: 9)).accessibilityHidden(true)
      Text(name).font(.inter(16, .medium)).foregroundStyle(.white)
      Spacer(minLength: 0)
      HStack(spacing: 6) {
        if !value.isEmpty { Text(value).font(.inter(15, .regular)) }
        if chevron {
          Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold))
            .opacity(0.55).accessibilityHidden(true)
        }
      }.foregroundStyle(HexStyle.muted)
    }.padding(.horizontal, 14).frame(minHeight: 54).contentShape(Rectangle())
  }

  private func toggle(_ name: String, _ symbol: String, _ color: Color, _ enabled: Binding<Bool>) -> some View {
    Toggle(isOn: enabled) {
      HStack(spacing: 12) {
        Group {
          if symbol == "arrow.up.right" { ScanSymbol.improving.icon(17) }
          else if symbol == "mappin" { ScanSymbol.pin.icon(17) }
          else { Image(systemName: symbol).font(.system(size: 15, weight: .medium)) }
        }.frame(width: 30, height: 30).foregroundStyle(HexStyle.background)
          .background(color, in: RoundedRectangle(cornerRadius: 9)).accessibilityHidden(true)
        Text(name).font(.inter(16, .medium)).foregroundStyle(.white)
      }
    }.tint(HexStyle.teal).padding(.horizontal, 14).frame(minHeight: 54)
  }

  private var preferences: some View {
    group {
      Menu {
        Picker("Default quality", selection: $qualityName) {
          ForEach(ScanQuality.allCases, id: \.self) { quality in
            Text(quality.rawValue.capitalized).tag(quality.rawValue)
          }
        }
      } label: {
        row("Default quality", "pentagon", HexStyle.amber,
          value: (ScanQuality(rawValue: qualityName) ?? .fast).rawValue.capitalized)
      }.accessibilityIdentifier("settings.quality")
      divider
      toggle("Keep improving", "arrow.up.right", HexStyle.teal, $improving)
      divider
      toggle("Live stream", "dot.radiowaves.left.and.right", HexStyle.teal, $stream)
        .accessibilityIdentifier("settings.stream")
      divider
      toggle("Upload 4K video live on cellular", "antenna.radiowaves.left.and.right", HexStyle.teal, $cellularUploads)
        .accessibilityIdentifier("settings.cellularUploads")
    }
  }

  private var location: some View {
    group {
      NavigationLink { GlobeScreen(registry: registry) } label: {
        row("Globe", "globe", HexStyle.teal)
      }.accessibilityIdentifier("settings.globe")
      divider
      toggle("Auto-join places", "mappin", HexStyle.muted, $join)
        .accessibilityIdentifier("settings.join")
      divider
      Button { showStorage = true } label: {
        row("Scans on phone", "text.alignleft", HexStyle.muted)
      }.accessibilityIdentifier("settings.storageList")
    }
  }

  private var accountValue: String {
    switch PhoneAccount.shared.step {
    case .signedIn(let email, _): email
    case .lapsed: "Sign in again"
    case .age, .code: "Sign in"
    case .signedOut: APICredentials.token.isEmpty ? "Sign in" : APICredentials.writeToken.isEmpty ? "App key" : "Token"
    }
  }

  private var personal: some View {
    group {
      toggle("Voice", "mic", HexStyle.lilac, $voice)
      divider
      Button { account.toggle() } label: {
        row("Account", "person.crop.circle", HexStyle.lilac, value: accountValue)
      }.accessibilityLabel("Account").accessibilityIdentifier("settings.account")
        .accessibilityValue(account ? "Expanded" : "Collapsed")
      if account {
        if PhoneAccount.shared.auth != nil { AccountSection(account: .shared) }
        // The shared key is for our own builds, not customers.
        if testingAvailable || PhoneAccount.shared.auth == nil { credentials.padding(.horizontal, 14) }
      }
      divider
      row("Storage", "internaldrive", HexStyle.muted, value: storage, chevron: false)
        .accessibilityElement(children: .combine).accessibilityIdentifier("settings.storage")
    }
  }

  /// Legal pack B6: policy pages and reporting, served by the web app.
  @ViewBuilder private var legal: some View {
    let web = registry.configuration.webBaseURL
    if let privacy = LegalLinks.privacy(web), let terms = LegalLinks.terms(web),
      let report = LegalLinks.report(web) {
      group {
        Link(destination: privacy) { row("Privacy", "hand.raised", HexStyle.muted) }
          .accessibilityIdentifier("settings.privacy")
        divider
        Link(destination: terms) { row("Terms", "doc.text", HexStyle.muted) }
          .accessibilityIdentifier("settings.terms")
        divider
        Link(destination: report) { row("Report a problem", "flag", HexStyle.muted) }
          .accessibilityIdentifier("settings.report")
      }
    }
  }

  private var extra: some View {
    group {
      toggle("Live splat", "circle.hexagongrid.fill", HexStyle.teal, $splat.previewEnabled)
        .accessibilityIdentifier("settings.liveSplat")
      if splat.previewEnabled {
        divider
        Menu {
          Picker("Preview", selection: $splat.previewStyle) {
            ForEach(ScanPreviewStyle.allCases, id: \.self) { Text($0.rawValue).tag($0) }
          }
        } label: { row("Preview", "eye", HexStyle.teal, value: splat.previewStyle.rawValue) }
        divider
        toggle("Coverage", "paintpalette", HexStyle.teal, $splat.coverageColoursEnabled)
      }
      divider
      toggle("Scan mode", "square.split.2x1", HexStyle.teal, $modeSwitch)
        .accessibilityIdentifier("settings.scanMode")
      divider
      Menu {
        ForEach(ModelEngine.allCases, id: \.self) { item in
          Button { engineName = item.rawValue } label: {
            Label(item == .triangles ? "Triangles" : "Area", systemImage: item.symbol)
          }.disabled(!ModelCapabilities.available(item))
            .accessibilityAddTraits(engine == item ? .isSelected : [])
            .accessibilityIdentifier("engine.\(item.rawValue)")
        }
      } label: {
        row("Engine", engine.symbol, HexStyle.muted, value: engine == .triangles ? "Triangles" : "Area")
      }
      divider
      toggle("Phone model", "iphone", HexStyle.muted, Binding(get: { ModelQueue.shared.enabled },
        set: { ModelQueue.shared.setEnabled($0) }))
        .accessibilityLabel("On-phone model").accessibilityIdentifier("model.onPhone")
      if engine == .triangles {
        divider
        toggle("Model video", "video", HexStyle.muted, $modelVideo).accessibilityIdentifier("model.video")
      }
    }
  }

  private var debugControls: some View {
    HStack(spacing: 24) {
      #if DEBUG
        Image(systemName: "server.rack").accessibilityLabel("Server")
          .accessibilityValue(registry.configuration.baseURL?.absoluteString ?? "")
          .accessibilityIdentifier("settings.server")
        Image(systemName: "switch.2").accessibilityLabel("Providers")
          .accessibilityIdentifier("settings.providers")
          .accessibilityValue(
            PieceRegistry.options.map { "\($0.key):\(registry.choice($0.key))" }.joined(separator: ","))
      #endif
      Button("Testing", systemImage: "wrench.and.screwdriver") {
        testing = true
        showTesting = true
      }.frame(minHeight: 44).accessibilityIdentifier("settings.testing")
    }
  }

  var body: some View {
    VStack(spacing: 22) {
      HStack {
        Button { dismiss() } label: { RoundIcon(symbol: "chevron.left", solid: true, size: 15) }
          .accessibilityLabel("Back").accessibilityIdentifier("settings.back")
        Spacer()
        Text("Settings").placeTitle(22)
          .frame(minHeight: 44).contentShape(Rectangle())
          .onLongPressGesture {
            if testingAvailable {
              diagnostics.toggle()
              advanced = diagnostics
            }
          }
          .accessibilityIdentifier("settings.title")
        Spacer()
        Color.clear.frame(width: 44, height: 44)
      }.padding(.horizontal, 20)
      ScrollView {
        VStack(spacing: 18) {
          if diagnostics && testingAvailable { debugControls }
          personal
          legal
          if advanced {
            preferences
            location
            extra
          }
        }.padding(.horizontal, 16).padding(.bottom, 40)
      }.scrollIndicators(.hidden)
    }.padding(.top, 58).ignoresSafeArea(.container).statusBarHidden()
    .background(HexStyle.background.ignoresSafeArea()).foregroundStyle(.white)
    .buttonStyle(.plain)
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("settings.screen")
    .toolbar(.hidden, for: .navigationBar)
    .task {
      let root = CaptureRow.root.deletingLastPathComponent()
      let bytes = await Task.detached(priority: .utility) { ScanStorage.bytes(at: root) }.value
      storage = ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }
    .navigationDestination(isPresented: $showStorage) {
      CapturesScreen(registry: registry, canScan: scanFromStorage != nil) { row in
        showStorage = false
        scanFromStorage?(row)
      }
    }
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
