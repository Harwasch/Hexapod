import Foundation
import SwiftUI

@MainActor struct PlaceScreen: View {
  let registry: PieceRegistry
  let place: ScanPlace
  @Binding var route: PlaceRoute
  let zoom: Namespace.ID
  let live, offline, canScan: Bool
  let back, scan: () -> Void
  let reload: @MainActor () async -> Void
  @State private var connectionRetry = 0
  @State private var refreshed: CaptureRow?
  @State private var viewer = PlaceViewer()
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

  var body: some View {
    ZStack {
      HexStyle.bg.overlay { model }.clipped()
        .matchedGeometryEffect(id: place.id, in: zoom).ignoresSafeArea()
      VStack(spacing: 8) {
        header
        if viewer.moved && ModelQueue.shared.active == nil {
          Button { viewer.centre() } label: {
            Label("Centre", systemImage: "scope").padding(.horizontal, 14).frame(minHeight: 44).cameraGlass()
          }.accessibilityLabel("Recenter").accessibilityIdentifier("viewer.center")
            .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 16)
        }
        if place.simulated || UIFixtureLaunch.active { SimulatedTag() }
        if offline || row?.serverUnavailable == true || viewer.failed {
          Button {
            connectionRetry += 1
            if viewer.failed { viewer.retry += 1 }
            Task { await reload() }
          } label: {
            Label("Retry", systemImage: "arrow.clockwise")
              .padding(.horizontal, 16).frame(minHeight: 44).cameraGlass()
          }.accessibilityIdentifier("place.retry")
        }
        Spacer()
        if canScan { PlaceScanButton(scan: scan).padding(.bottom, 12) }
      }.transition(AnyTransition.opacity.animation(
        reduced || LaunchMode.current.isUITest ? nil : .easeInOut(duration: 0.32)))
    }.buttonStyle(.plain)
    .modifier(PlaceRefresh(row: selected, registry: registry, retry: connectionRetry, refreshed: $refreshed))
    .sheet(isPresented: Binding(get: { route.panel != nil }, set: { if !$0 { route.panel = nil } })) {
      NavigationStack { panel }
        .presentationDetents(detents)
        .presentationCornerRadius(HexStyle.large)
        .presentationBackground(HexStyle.up)
        .foregroundStyle(HexStyle.ink).tint(HexStyle.ink)
    }
  }

  private var header: some View {
    let status = place.caption(row, status: { $0.placeStatus })
    return HStack(spacing: 10) {
      Button(action: back) { RoundIcon(symbol: "arrow.left") }
        .accessibilityLabel("Places").accessibilityIdentifier("place.back")
      VStack(alignment: .leading, spacing: 1) {
        HStack(spacing: 10) {
          Text(place.displayName).placeTitle()
          if live { PlaceCaption(status: status, date: row?.date, live: true, header: true) }
        }
        if !live { PlaceCaption(status: status, date: row?.date, live: false, header: true) }
      }
      Spacer(minLength: 0)
      Button { route.panel = .more } label: { RoundIcon(symbol: "ellipsis") }
        .accessibilityLabel("More").accessibilityIdentifier("place.more")
    }.padding(.horizontal, 16)
      .background(LinearGradient(colors: [HexStyle.bg.opacity(0.84), .clear],
        startPoint: .top, endPoint: .bottom).ignoresSafeArea())
  }

  @ViewBuilder private var model: some View {
    if let item = canvas {
      let capture = item.id == row?.id ? (row ?? item) : item
      if capture.saving { CaptureThumbnail(video: capture.video, cache: false) }
      else if capture.local.interrupted { interruptedIcon.font(.largeTitle) }
      else if ModelQueue.shared.active != nil { CaptureThumbnail(video: capture.video) }
      else {
        ScanViewer(capture: capture.local, source: source(capture), placeViewer: viewer)
          .id(capture.id)
      }
    } else { PlacePlaceholder(empty: place.server.isEmpty) }
  }

  private var detents: Set<PresentationDetent> {
    if case .actions = route.panel { return [.large] }
    return [.medium, .large]
  }

  @ViewBuilder private var panel: some View {
    switch route.panel {
    case .actions(let id):
      if let capture = place.scans.first(where: { $0.id == id }) {
        ScanActions(registry: registry, capture: id == row?.id ? (row ?? capture) : capture,
          close: { route.panel = nil },
          onDeleted: {
            route.panel = nil
            Task { await reload() }
          }).id(id)
      }
    case .more, .scans:
      VStack(spacing: 8) {
        HStack {
          if route.panel == .scans {
            Button { route.panel = .more } label: { RoundIcon(symbol: "arrow.left") }
              .accessibilityLabel("More")
          }
          Text(route.panel == .scans ? "Scans" : place.displayName).placeTitle()
          Spacer()
          Button { route.panel = nil } label: { RoundIcon(symbol: "xmark") }
            .accessibilityLabel("Close").accessibilityIdentifier("place.close")
        }
        ScrollView {
          LazyVStack(spacing: 2) {
            if route.panel == .scans { scans } else { more }
          }
        }
      }.padding(16).buttonStyle(.plain)
    case nil: EmptyView()
    }
  }

  @ViewBuilder private var more: some View {
    if !place.timeline.isEmpty {
      Button { route.panel = .scans } label: {
        line("Scans", "square.stack.3d.up", value: String(place.timeline.count))
      }.accessibilityIdentifier("place.scans")
    }
    if let row {
      Button { route.panel = .actions(row.id) } label: {
        line("Scan options", "slider.horizontal.3")
      }.accessibilityIdentifier("place.actions")
      if !row.local.interrupted, !row.saving, let url = shareItem(row) {
        ShareLink(item: url) { line("Share", "square.and.arrow.up") }
          .accessibilityLabel("Share").accessibilityIdentifier("place.share")
      }
    }
    if ModelQueue.shared.active == nil {
      if let url = viewer.shareURL {
        ShareLink(item: url) { line("Share model", "cube") }
      }
      if viewer.canCut {
        Button {
          viewer.cutaway.toggle()
          route.panel = nil
        } label: {
          HStack {
            line("Walls", "square.split.2x1")
            Capsule().fill(viewer.cutaway ? HexStyle.line : HexStyle.ink).frame(width: 40, height: 24)
              .overlay(alignment: viewer.cutaway ? .leading : .trailing) {
                Circle().fill(viewer.cutaway ? HexStyle.ink : HexStyle.bg).padding(4)
              }
          }.contentShape(Rectangle())
        }.accessibilityLabel("Cutaway").accessibilityValue(viewer.cutaway ? "On" : "Off")
          .accessibilityIdentifier("viewer.cutaway")
      }
      if viewer.choices.count > 1 {
        ForEach(viewer.choices, id: \.self) { layer in
          let active = viewer.layer(available: viewer.choices) == layer
          Button {
            viewer.select(layer)
            route.panel = nil
          } label: { line(layer.rawValue, active ? "checkmark.circle" : "circle") }
            .accessibilityAddTraits(active ? .isSelected : [])
        }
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
        line(visit.startedAt.formatted(date: .abbreviated, time: .shortened), "icloud", value: "Cloud")
          .foregroundStyle(HexStyle.mute)
      }
    }
  }

  private func scanRow(_ capture: CaptureRow) -> some View {
    let status = capture.placeStatus
    return HStack(spacing: 8) {
      Button { route.open(place, scan: capture.id) } label: {
        HStack(spacing: 10) {
          if capture.local.interrupted && !capture.saving { interruptedIcon }
          else {
            CaptureThumbnail(video: capture.video, cache: !capture.saving)
              .frame(width: 54, height: 44).clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
          }
          VStack(alignment: .leading, spacing: 3) {
            if capture.date != .distantPast {
              Text(capture.date.formatted(date: .abbreviated, time: .shortened))
                .font(.instrument(.body, strong: true))
            }
            if let duration = capture.details?.duration {
              Text(CapturePhase.time(duration)).font(.counter(.caption)).foregroundStyle(HexStyle.mute)
            }
          }
          Spacer(minLength: 0)
          if ["Uploading", "Paused"].contains(status.word) {
            UploadIndicator(upload: capture.transfer(backgrounded: phase == .background))
          } else {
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
