import Foundation
import SwiftUI

@MainActor struct PlaceScreen: View {
  let registry: PieceRegistry
  let place: ScanPlace
  @Binding var route: PlaceRoute
  let zoom: Namespace.ID
  let live, offline, canScan: Bool
  let issue: HistoryIssue?
  let back, scan: () -> Void
  let reload: @MainActor () async -> Void
  @State private var connectionRetry = 0
  @State private var refreshed: CaptureRow?
  @State private var stills: [CameraStill] = []
  @State private var snapshot: PlaceSnapshot?
  @State private var presentViewer = PlaceViewer()
  @State private var datedViewer: PlaceViewer?
  @State private var clock = ActivityPlayback(now: LaunchMode.current.date())
  @State private var data: ActivityData?
  @State private var activity: CameraActivity?
  @State private var rules: PlaceAlerts?
  @AppStorage(ExpertTab.preference) private var expert = false
  @State private var full = false
  @State private var flying = false

  @State private var savedModels: [PlaceModelPart]?

  private var viewer: PlaceViewer { datedViewer ?? presentViewer }
  /// The whole place, except while one of its earlier scans is chosen in the list.
  private var models: PlaceModels? {
    #if DEBUG
      if let board = PlaceBoards.models(place.id) { return board }
    #endif
    guard let feed, route.scanID == nil || route.scanID == place.latest?.id,
      let parts = snapshot?.models ?? savedModels, !parts.isEmpty else { return nil }
    return PlaceModels(feed: feed, parts: parts)
  }
  private var feed: PlaceFeed? {
    guard !LaunchMode.current.isUITest else { return nil }
    return PlaceFeed(place: place.id, configuration: registry.configuration)
  }
  private var lineData: ActivityData { data ?? activityData() }
  private func activityData() -> ActivityData {
    ActivityData(place: place, snapshot: snapshot, activity: activity,
      now: LaunchMode.current.date(), fixture: LaunchMode.current.isUITest)
  }
  private var lineEnd: Date { lineData.end(now: LaunchMode.current.date(), live: live) }
  private var past: Bool { clock.cursor != nil }
  private var atPresent: Bool { live && !past }
  @AppStorage(CameraExtras.scanTools) private var scanTools = false
  @Environment(\.accessibilityReduceMotion) private var reduced
  @Environment(\.scenePhase) private var phase

  private var selected: CaptureRow? {
    place.scans.first { $0.id == route.scanID } ?? place.latest
  }

  private var row: CaptureRow? {
    if let refreshed, refreshed.id == selected?.id { return refreshed }
    return selected
  }

  private func source(_ row: CaptureRow) -> ViewerSource? {
    ViewerSource(capture: row.local, api: registry.configuration.apiRoot,
      remote: row.remote, fixture: LaunchMode.current.isUITest)
  }

  private var canvas: CaptureRow? {
    place.canvas(selected: route.scanID) { item in
      let capture = item.id == row?.id ? (row ?? item) : item
      guard !capture.saving, !capture.local.interrupted else { return false }
      return ModelQueue.shared.jobs[capture.id]?.phase == .ready ||
        FileManager.default.fileExists(atPath: ScanSidecars(capture: capture.local.directory).meshURL.path)
        || capture.local.phoneSplat != nil || source(capture) != nil
    }
  }

  private var hasExpertTools: Bool {
    row != nil || !lineData.lanes.isEmpty || snapshot?.sensors.contains(where: { $0.camera }) == true
  }

  private var expertOpen: Bool { route.panel == .expert && hasExpertTools }

  private var expertRow: CaptureRow? {
    if let cursor = clock.cursor {
      let id = lineData.visit(at: cursor)?.local
      return place.scans.first { $0.id == id }
    }
    if let canvas, canvas.id != row?.id { return canvas }
    return row
  }

  var body: some View {
    GeometryReader { geometry in
      let size = geometry.size
      let side = size.width > size.height
      let width = side ? (full ? size.width / 2 : min(280, size.width / 2)) : size.width
      let height = side ? size.height : CGFloat(ExpertTab.height(Double(size.height), full: full))
      let sideTime = side && route.panel == .activity
      ZStack(alignment: .bottomTrailing) {
        stage(sideTime: sideTime)
          .padding(.bottom, expertOpen && !side ? CGFloat(ExpertTab.height(Double(size.height), full: false)) : 0)
          .padding(.trailing, sideTime ? size.width / 2 : (expertOpen && side ? width : 0))
          .frame(width: size.width, height: size.height, alignment: .top)
        if sideTime {
          strip(expanded: true, chartLimit: min(222, max(44, size.height - 188)))
            .frame(width: size.width / 2, height: size.height, alignment: .bottom)
        }
        if expertOpen {
          tools.frame(width: width, height: height)
            .transition(reduced ? AnyTransition.identity : AnyTransition.move(edge: side ? .trailing : .bottom))
        }
      }
    }
    .onChange(of: hasExpertTools, initial: true) { _, available in
      if available { route.restoreExpert(enabled: expert) }
      else if route.panel == .expert { route.closePanel() }
    }
    .onChange(of: route.panel) { _, panel in if panel != .expert { full = false } }
    .buttonStyle(.plain)
    .modifier(PlaceRefresh(row: selected, registry: registry, retry: connectionRetry, refreshed: $refreshed))
    .task(id: phase == .active ? place.id : nil) {
      guard phase == .active else { return }
      await readPlace()
    }
    .onChange(of: place.timeline.map(\.id), initial: true) { _, _ in updateLine() }
    .onChange(of: route.panel) { _, panel in
      if panel != .activity { clock.pause(); clock.endInteraction() }
    }
    .onChange(of: clock.cursor == nil) { _, current in if current { datedViewer = nil } }
    .onChange(of: route.scanID) { _, _ in clock.live(now: lineEnd) }
    .task(id: phase == .active) {
      guard phase == .active else { clock.pause(); return }
      while !Task.isCancelled {
        clock.refresh(now: lineEnd)
        do { try await Task.sleep(for: .seconds(1)) } catch { return }
      }
    }
    .task(id: phase == .active ? place.id : nil) {
      guard phase == .active, let feed else { return }
      while !Task.isCancelled {
        let spans = try? await feed.activity(ActivityScale())
        guard !Task.isCancelled else { return }
        if let spans { activity = spans; updateLine() }
        do { try await Task.sleep(for: .seconds(live ? 5 : 15)) } catch { return }
      }
    }
    .sheet(isPresented: Binding(get: { route.sheetOpen }, set: { if !$0 { route.dismissSheet() } })) {
      NavigationStack { panel }
        .presentationDetents(detents)
        .presentationCornerRadius(HexStyle.large)
        .presentationBackground(HexStyle.up)
        .foregroundStyle(HexStyle.ink).tint(HexStyle.ink)
    }
  }

  private var tools: some View {
    let target = expertRow
    return ExpertSheet(viewer: viewer, row: target, source: target.flatMap { source($0) },
      data: lineData, clock: clock, cameras: (snapshot?.sensors ?? []).filter(\.camera),
      pictures: stills, feed: offline || issue != nil ? nil : feed,
      visibleModel: ModelQueue.shared.active == nil && (!past || datedViewer != nil),
      close: { show(nil) }, openTime: { show(.activity) }, full: $full)
  }

  private var retryAction: PlaceRetry? {
    if viewer.needsRetry(issue: issue, offline: offline, unavailable: row?.serverUnavailable == true) {
      return .refresh
    }
    guard !past, let row else { return nil }
    let queue = CaptureUploadQueue.shared
    let models = ModelQueue.shared
    let job = models.jobs[row.id]?.phase
    let transfer = row.transfer(backgrounded: phase == .background)
    let reason = queue.issues[row.id]
    guard job == .failed || transfer.phase == .failed || reason == "Retry cloud" else { return nil }
    return PlaceRetry.scan(row, upload: transfer, issue: reason,
      signedIn: issue != .signIn && !APICredentials.token.isEmpty,
      model: job, canBuild: models.enabled && models.active != row.id)
  }

  private func retry(_ action: PlaceRetry) {
    guard retryAction == action else { return }
    switch action {
    case .refresh:
      connectionRetry += 1
      if viewer.failed { viewer.retry += 1 }
      Task { await reload() }
    case .phone:
      if let row { ModelQueue.shared.retry(row.id) }
    case .upload:
      if let row { Task { await CaptureUploadQueue.shared.enqueue(row.local, manual: true) } }
    }
  }

  private func stage(sideTime: Bool) -> some View {
    VStack(spacing: 0) {
      header
      HStack(spacing: 8) {
        if issue == .signIn {
          HistorySignIn(registry: registry, reload: reload)
        }
        if let retryAction {
          Button { retry(retryAction) } label: {
            Label("Retry", systemImage: "arrow.clockwise")
              .padding(.horizontal, 16).frame(minHeight: 44).cameraGlass()
          }.accessibilityIdentifier("place.retry")
        }
      }
      HexStyle.bg.overlay {
        ZStack {
          if datedViewer == nil || !past || ModelQueue.shared.active != nil {
            model.accessibilityHidden(past)
          }
          if let instant = clock.cursor, ModelQueue.shared.active == nil {
            ActivityCanvas(place: place, data: lineData, instant: instant, feed: feed,
              source: source, displayed: $datedViewer)
          }
        }
      }.clipped()
        .matchedGeometryEffect(id: place.id, in: zoom)
      if viewer.moved && !full && ModelQueue.shared.active == nil {
        Button { viewer.centre() } label: {
          Label("Centre", systemImage: "scope").padding(.horizontal, 14).frame(minHeight: 44).cameraGlass()
        }.accessibilityLabel("Recenter").accessibilityIdentifier("viewer.center")
          .frame(maxWidth: .infinity, alignment: .trailing).padding(.horizontal, 16).padding(.vertical, 10)
      }
      if !expertOpen && !sideTime { dock.layoutPriority(1) }
    }
  }

  private func updateLine() {
    data = activityData()
    clock.refresh(now: lineEnd)
  }

  private func readPlace() async {
    #if DEBUG
      if PlaceBoards.enabled, place.name == "Workshop", let folder = LaunchMode.current.previewDirectory,
        let image = await CapturePreview.image(directory: folder, cache: false) {
        let picture = CameraPicture(id: UUID(), name: "Shelf", date: LaunchMode.current.date(),
          version: 1, turns: 0, simulated: true)
        stills = [CameraStill(picture: picture, image: image)]
        snapshot = PlaceBoards.snapshot(place, camera: picture.id)
        activity = CameraActivity(sensors: [.init(id: picture.id, spans: [
          .init(start: picture.date.addingTimeInterval(-5 * 86400), end: picture.date)])])
        updateLine()
      }
    #endif
    guard let feed else { return }
    if savedModels == nil { savedModels = await PlaceModelStore.shared.saved(feed.scene) }
    while !Task.isCancelled {
      if let update = try? await feed.snapshot(), !Task.isCancelled {
        snapshot = update
        updateLine()
        let pictures = update.pictures
        stills.removeAll { still in !pictures.contains { $0.id == still.id } }
        for picture in pictures {
          if stills.contains(where: { $0.id == picture.id && $0.picture.version == picture.version }) { continue }
          guard !Task.isCancelled else { return }
          if let next = try? await CameraStill.load(picture, from: feed), !Task.isCancelled {
            if let index = stills.firstIndex(where: { $0.id == picture.id }) { stills[index] = next }
            else { stills.append(next) }
          }
        }
        if stills.isEmpty && route.panel == .cameras { route.panel = nil }
      }
      do { try await Task.sleep(for: .seconds(live ? 5 : 15)) } catch { return }
    }
  }

  private func show(_ panel: PlaceRoute.Panel?) {
    withAnimation(reduced || LaunchMode.current.isUITest ? nil : .easeInOut(duration: 0.24)) {
      route.panel = panel
    }
  }

  @ViewBuilder private var dock: some View {
    switch route.panel {
    case .cameras, .picture:
      CameraTray(stills: stills, route: $route).fixedSize(horizontal: false, vertical: true)
    case .activity:
      strip(expanded: true)
    default:
      VStack(spacing: 26) {
        if lineData.hasActivity { strip(expanded: false) }
        PlaceDock(canScan: canScan, hasPictures: !stills.isEmpty,
          cameras: { show(.cameras) }, scan: scan)
      }
    }
  }

  private func strip(expanded: Bool, chartLimit: CGFloat = 222) -> some View {
    ActivityStrip(data: lineData, clock: clock, expanded: expanded, live: live, dated: datedViewer != nil,
      open: { show(.activity) }, close: { show(nil) }, more: { show(.timeOptions) }, chartLimit: chartLimit)
      .transition(reduced ? AnyTransition.identity : AnyTransition.move(edge: .bottom))
  }

  private var header: some View {
    let status = place.caption(row, status: { $0.placeStatus })
    let date = row?.date ?? place.server.first?.startedAt
    return HStack(spacing: 10) {
      Button {
        if route.panel == nil { back() } else { route.closePanel() }
      } label: { RoundIcon(symbol: "arrow.left") }
        .accessibilityLabel(route.panel == nil ? "Places" : "Back").accessibilityIdentifier("place.back")
      VStack(alignment: .leading, spacing: 1) {
        HStack(spacing: 10) {
          Text(place.displayName).placeTitle()
          if atPresent { PlaceCaption(status: status, date: date, live: true, header: true) }
        }
        if !live && !past { PlaceCaption(status: status, date: date, live: false, header: true) }
      }
      Spacer(minLength: 0)
      if place.simulated || lineData.simulated || stills.contains(where: { $0.picture.simulated }) || UIFixtureLaunch.active {
        SimulatedTag().lineLimit(1).fixedSize(horizontal: true, vertical: false)
      }
      Button { route.panel = .more } label: { RoundIcon(symbol: "ellipsis") }
        .accessibilityLabel("More").accessibilityIdentifier("place.more")
    }.padding(.horizontal, 16)
      .background(LinearGradient(colors: [HexStyle.bg.opacity(0.84), .clear],
        startPoint: .top, endPoint: .bottom).ignoresSafeArea())
  }

  @ViewBuilder private var model: some View {
    let viewer = presentViewer
    if let item = canvas {
      let capture = item.id == row?.id ? (row ?? item) : item
      if capture.saving { CaptureThumbnail(video: capture.video, cache: false) }
      else if capture.local.interrupted { IncompletePicture(directory: capture.local.directory) }
      else if ModelQueue.shared.active != nil { CaptureThumbnail(video: capture.video) }
      else {
        ScanViewer(capture: capture.local, source: source(capture), placeViewer: viewer, place: models)
          .id(capture.id)
      }
    } else if let models, ModelQueue.shared.active == nil { PlaceModelCanvas(models: models, controls: viewer) }
    else { PlacePlaceholder(empty: place.server.isEmpty) }
  }

  private var detents: Set<PresentationDetent> {
    if case .actions = route.panel { return [.large] }
    return [.medium, .large]
  }

  @ViewBuilder private var panel: some View {
    switch route.panel {
    case .timeOptions:
      ActivityOptions(data: lineData, clock: clock, feed: feed, rules: $rules, close: { route.dismissSheet() })
        .task {
          guard let feed else { return }
          let latest = try? await feed.alerts()
          if !Task.isCancelled { rules = latest }
        }
    case .actions(let id):
      if let capture = place.scans.first(where: { $0.id == id }) {
        ScanActions(registry: registry, capture: id == row?.id ? (row ?? capture) : capture,
          close: { route.panel = nil },
          onDeleted: {
            route.panel = nil
            Task { await reload() }
          }).id(id)
      }
    case .more, .scans, .share:
      VStack(spacing: 8) {
        HStack {
          if route.panel != .more {
            Button { route.panel = .more } label: { RoundIcon(symbol: "arrow.left") }
              .accessibilityLabel("More")
          }
          Text(route.panel == .scans ? "Scans" : route.panel == .share ? "Share" : place.displayName).placeTitle()
          Spacer()
          Button { route.panel = nil } label: { RoundIcon(symbol: "xmark") }
            .accessibilityLabel("Close").accessibilityIdentifier("place.close")
        }
        ScrollView {
          LazyVStack(spacing: 2) {
            if route.panel == .scans { scans }
            else if route.panel == .share { shareChoices }
            else { more }
          }
        }
      }.padding(16).buttonStyle(.plain)
    default: EmptyView()
    }
  }

  @ViewBuilder private var more: some View {
    if hasExpertTools {
      HStack(spacing: 4) {
        Button {
          expert = true
          show(.expert)
        } label: {
          Text("Expert").font(.instrument(.label)).frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
            .contentShape(Rectangle())
        }.accessibilityIdentifier("expert.open")
        Toggle("Expert", isOn: Binding(get: { expert }, set: { value in
          expert = value
          if value { show(.expert) }
        })).toggleStyle(HexToggleStyle(markOnly: true)).frame(minHeight: 44)
          .accessibilityLabel("Expert").accessibilityIdentifier("expert.enabled")
      }.padding(.horizontal, 8)
    }
    if !place.timeline.isEmpty {
      Button { route.showScans(place) } label: {
        line("Scans", "square.stack.3d.up", value: String(place.timeline.count))
      }.accessibilityIdentifier("place.scans")
    }
    if shares.count > 1 {
      Button { route.panel = .share } label: { line("Share", "square.and.arrow.up") }
        .accessibilityIdentifier("place.share")
    } else if let item = shares.first {
      ShareLink(item: item) { line("Share", "square.and.arrow.up") }
        .accessibilityLabel("Share").accessibilityIdentifier("place.share")
    }
    if TestBuild.active, let models {
      Button { flying = true } label: { line("Fly here", "paperplane", value: "Simulated") }
        .accessibilityIdentifier("place.fly")
        .fullScreenCover(isPresented: $flying) {
          RehearsalScreen(surface: { try await PlaceFlight.surface(models) })
        }
    }
    if offline || place.timeline.isEmpty {
      Button {
        route.panel = nil
        Task { await reload() }
      } label: { line("Reload", "arrow.clockwise") }
    }
  }

  private func line(_ title: String, _ symbol: String, value: String = "") -> some View {
    HStack(spacing: 12) {
      Image(systemName: symbol).frame(width: 24)
      Text(title)
      Spacer()
      Text(value).foregroundStyle(HexStyle.mute)
    }.font(.instrument(.label)).padding(.horizontal, 8).frame(minHeight: 48).contentShape(Rectangle())
  }

  @ViewBuilder private var scans: some View {
    ForEach(place.timeline) { entry in
      switch entry {
      case .local(let item):
        scanRow(item.id == row?.id ? (row ?? item) : item)
      case .server(let visit):
        line(visit.startedAt.placeTimestamp(), "icloud")
          .foregroundStyle(HexStyle.mute)
      }
    }
  }

  private func scanRow(_ capture: CaptureRow) -> some View {
    let status = capture.placeStatus
    return HStack(spacing: 8) {
      Button {
        if route.scanID != capture.id {
          presentViewer = PlaceViewer()
          refreshed = nil
        }
        clock.live(now: lineEnd)
        route.open(place, scan: capture.id)
      } label: {
        HStack(spacing: 10) {
          if capture.local.interrupted && !capture.saving { interruptedIcon }
          else {
            CaptureThumbnail(video: capture.video, cache: !capture.saving)
              .frame(width: 54, height: 44).clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
          }
          VStack(alignment: .leading, spacing: 3) {
            if capture.date != .distantPast {
              Text(capture.date.placeTimestamp())
                .font(.instrument(.body, strong: true))
            }
            if let duration = capture.details?.duration {
              Text(CapturePhase.time(duration)).font(.counter(.caption)).foregroundStyle(HexStyle.mute)
            }
          }
          Spacer(minLength: 0)
          if ["Uploading", "Paused"].contains(status.word) {
            UploadIndicator(upload: capture.transfer(backgrounded: phase == .background))
          } else if status.word != "Cloud" {
            Text(status.text).font(.counter(.caption)).foregroundStyle(HexStyle.mute)
          }
        }.padding(.vertical, 8).contentShape(Rectangle())
      }.accessibilityAddTraits(row?.id == capture.id ? .isSelected : [])
        .accessibilityIdentifier("capture.row.\(capture.id)")
        .contextMenu { ScanShares(row: capture, registry: registry) }
      Button { route.panel = .actions(capture.id) } label: { RoundIcon(symbol: "ellipsis") }
        .accessibilityLabel("Scan options").accessibilityIdentifier("capture.options.\(capture.id)")
    }
  }

  private var shares: [URL] {
    var urls = [URL]()
    let visit = clock.cursor.flatMap { lineData.visit(at: $0) }
    let target = past ? place.scans.first { $0.id == visit?.local } : row
    if let row = target, !row.local.interrupted, !row.saving, let url = shareItem(row) { urls.append(url) }
    if ModelQueue.shared.active == nil, let model = viewer.shareURL, !urls.contains(model) { urls.append(model) }
    return urls
  }

  @ViewBuilder private var shareChoices: some View {
    ForEach(shares, id: \.self) { url in
      let model = url == viewer.shareURL
      ShareLink(item: url) { line(model ? "Model" : "Scan", model ? "cube" : "square.and.arrow.up") }
    }
  }

  private func shareItem(_ capture: CaptureRow) -> URL? {
    if let url = capture.local.cloudSplat?.shareURL(webBaseURL: registry.configuration.webBaseURL) { return url }
    if scanTools, let result = capture.local.phoneSplat { return result.url(for: capture.local) }
    if ModelQueue.shared.jobs[capture.id]?.phase == .ready {
      return ScanSidecars(capture: capture.local.directory).model
    }
    let file = capture.local.freed
      ? ScanSidecars(capture: capture.local.directory).directory.appendingPathComponent("poster.jpg")
      : capture.video
    return FileManager.default.fileExists(atPath: file.path) ? file : nil
  }
}
