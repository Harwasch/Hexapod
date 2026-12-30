import Foundation
import SwiftUI

/// The sheet shares space with the viewer so its visible pixels and its
/// picking viewport always match. Only the selected section is mounted.
@MainActor struct ExpertSheet: View {
  let viewer: PlaceViewer
  let row: CaptureRow?
  let source: ViewerSource?
  let data: ActivityData
  let clock: ActivityPlayback
  let cameras: [PlaceSnapshot.Sensor]
  let pictures: [CameraStill]
  let feed: PlaceFeed?
  let visibleModel: Bool
  let close, openTime: () -> Void
  @Binding var full: Bool

  @State private var preferred = ExpertTab.view
  @State private var overflow: Edge.Set = []
  @State private var files: ExpertFiles?
  @State private var offer: ExpertOffer?
  @State private var selectedCamera: UUID?
  @Environment(\.accessibilityReduceMotion) private var reduced
  @Environment(\.scenePhase) private var phase

  private var details: ExpertFiles? { files?.id == row?.id ? files : nil }
  private var exports: [URL] { details?.exports ?? [] }
  private var currentOffer: ExpertOffer? {
    #if DEBUG
      if PlaceBoards.enabled, row?.id == "Workshop", let scene = row?.visit?.sceneID {
        let status = ScanProgress(step: "ready", fraction: 1, failedStep: nil, error: nil, improve: nil)
        let quote = ImproveOption(id: "area", label: "Area", usd: [1, 2], minutes: 8, needsFocus: true)
        return ExpertOffer(scene: scene, scan: "Workshop", progress: status, options: [quote])
      }
    #endif
    guard let offer, offer.scan == row?.id, offer.scene == feed?.scene else { return nil }
    return offer
  }
  private var sections: [ExpertTab] {
    let viewing = visibleModel && viewer.captureID == row?.local.id && (viewer.rendered || viewer.choices.count > 1)
    let mesh = viewing && viewer.choices.contains(.mesh) &&
      !(viewer.failed && viewer.layer(available: viewer.choices) == .mesh)
    return ExpertTab.available(view: viewing, mesh: mesh, time: !data.lanes.isEmpty,
      events: !data.events.isEmpty, camera: !cameras.isEmpty, scan: row != nil,
      improve: currentOffer != nil, export: !exports.isEmpty)
  }
  private var section: ExpertTab? { sections.contains(preferred) ? preferred : sections.first }

  var body: some View {
    VStack(spacing: 0) {
      ZStack {
        HStack(spacing: 0) {
          Text("Expert").font(.instrument(.body, strong: true))
          Spacer()
          Button(action: close) {
            Image(systemName: "xmark").frame(width: 44, height: 44)
          }.accessibilityLabel("Close").accessibilityIdentifier("expert.close")
        }
        Button {
          withAnimation(reduced ? nil : .easeInOut(duration: 0.18)) { full.toggle() }
        } label: {
          Capsule().fill(HexStyle.mute).frame(width: 36, height: 3)
            .frame(width: 88, height: 44).contentShape(Rectangle())
        }.accessibilityLabel(full ? "Half height" : "Full height").accessibilityIdentifier("expert.grip")
      }.padding(.leading, 16).padding(.trailing, 6)
      divider
      tabs
      divider
      ScrollView {
        LazyVStack(alignment: .leading, spacing: 0) { tool }
          .padding(.horizontal, 16).padding(.bottom, 12)
      }.id(section)
    }
    .background(HexStyle.up.ignoresSafeArea(edges: .bottom))
    .overlay(alignment: .top) { divider }
    .foregroundStyle(HexStyle.ink).buttonStyle(.plain).font(.instrument(.caption))
    .onChange(of: section, initial: true) { _, tab in viewer.tool(tab) }
    .onChange(of: ObjectIdentifier(viewer)) { _, _ in viewer.tool(section) }
    .onDisappear { viewer.tool(nil) }
    .task(id: fileKey) { await loadFiles() }
    .task(id: request) { await readOffer() }
  }

  private var tabs: some View {
    ScrollViewReader { proxy in
      ScrollView(.horizontal, showsIndicators: false) {
        HStack(spacing: 10) {
          ForEach(sections, id: \.self) { tab in
            let active = tab == section
            Button {
              preferred = tab
              withAnimation(reduced || LaunchMode.current.isUITest ? nil : .easeInOut(duration: 0.18)) {
                proxy.scrollTo(tab, anchor: .center)
              }
            } label: {
              Text(tab.rawValue).font(.instrument(.body))
                .foregroundStyle(active ? HexStyle.ink : HexStyle.mute)
                .padding(.horizontal, 5).frame(minWidth: 44, minHeight: 44)
                .overlay(alignment: .bottom) { if active { HexStyle.ink.frame(height: 2) } }
                .contentShape(Rectangle())
            }.accessibilityIdentifier("expert.\(tab.rawValue)")
              .accessibilityAddTraits(active ? .isSelected : []).id(tab)
          }
        }.padding(.horizontal, 12)
      }.fixedSize(horizontal: false, vertical: true).accessibilityIdentifier("expert.tabs")
        .onScrollGeometryChange(for: Edge.Set.self) { geometry in
          var edges: Edge.Set = []
          if geometry.visibleRect.minX > 1 { edges.insert(.leading) }
          if geometry.visibleRect.maxX < geometry.contentSize.width - 1 { edges.insert(.trailing) }
          return edges
        } action: { _, edges in overflow = edges }
        .overlay {
          HStack(spacing: 0) {
            if overflow.contains(.leading) { fade(from: .leading, to: .trailing) }
            Spacer()
            if overflow.contains(.trailing) { fade(from: .trailing, to: .leading) }
          }.allowsHitTesting(false).accessibilityHidden(true)
        }
    }
  }

  private func fade(from: UnitPoint, to: UnitPoint) -> some View {
    LinearGradient(colors: [HexStyle.up, .clear], startPoint: from, endPoint: to).frame(width: 38)
  }

  private var divider: some View { HexStyle.line.frame(height: 1) }

  @ViewBuilder private var tool: some View {
    switch section {
    case .view: layers
    case .measure: measure
    case .time: time
    case .events: events
    case .camera: camera
    case .scan: if let row { scan(row) }
    case .improve: if let currentOffer { improve(currentOffer) }
    case .export:
      ForEach(exports, id: \.self) { url in
        ShareLink(item: url) {
          line(url.lastPathComponent) { Label(url.pathExtension.uppercased(), systemImage: "square.and.arrow.up") }
        }.accessibilityIdentifier("expert.file.\(url.lastPathComponent)")
      }
    case nil: EmptyView()
    }
  }

  private func line<Content: View>(_ title: String, @ViewBuilder value: () -> Content) -> some View {
    HStack(spacing: 10) {
      if !title.isEmpty { Text(title).foregroundStyle(HexStyle.mute) }
      Spacer(minLength: 0)
      value()
    }.frame(minHeight: 44).contentShape(Rectangle())
  }

  private func fact(_ name: String, _ value: String) -> some View {
    line(name) { Text(value).font(.counter(.caption)) }
  }

  private func choice(_ title: String, selected: Bool, action: @escaping () -> Void) -> some View {
    Button(action: action) {
      Text(title).padding(.horizontal, 7).frame(minWidth: 44, minHeight: 44)
        .background(selected ? HexStyle.line : .clear, in: RoundedRectangle(cornerRadius: 4))
        .contentShape(Rectangle())
    }.accessibilityAddTraits(selected ? .isSelected : [])
  }

  @ViewBuilder private var layers: some View {
    ForEach(viewer.choices, id: \.self) { layer in
      let active = viewer.layer(available: viewer.choices) == layer
      Button { if !active { viewer.select(layer) } } label: {
        line(layer.name(model: source?.format == .model)) {
          Image(systemName: active ? "checkmark.circle.fill" : "circle").font(.instrument(.label))
        }
      }.accessibilityAddTraits(active ? .isSelected : []).accessibilityIdentifier("expert.layer.\(layer.rawValue)")
    }
    if viewer.canCut {
      Button { viewer.cutaway.toggle() } label: {
        line("Walls") {
          Capsule().fill(viewer.cutaway ? HexStyle.line : HexStyle.ink).frame(width: 40, height: 24)
            .overlay(alignment: viewer.cutaway ? .leading : .trailing) {
              Circle().fill(viewer.cutaway ? HexStyle.ink : HexStyle.bg).padding(4)
            }
        }
      }.accessibilityLabel("Cutaway").accessibilityValue(viewer.cutaway ? "On" : "Off")
        .accessibilityIdentifier("viewer.cutaway")
    }
    if viewer.rendered {
      line("View") {
        ForEach(ViewAxis.allCases, id: \.self) { axis in
          choice(axis.rawValue, selected: viewer.axis == axis) { viewer.orient(axis) }
            .accessibilityIdentifier("expert.axis.\(axis.rawValue)")
        }
      }
    }
  }

  private var measure: some View {
    VStack(spacing: 0) {
      line("") {
        ForEach(MeshMeasure.Mode.allCases, id: \.self) { mode in
          choice(mode.rawValue, selected: viewer.measurement.mode == mode) {
            viewer.measurement.choose(mode)
          }.accessibilityIdentifier("expert.mode.\(mode.rawValue)")
        }
      }
      line("Points") {
        Text(String(viewer.measurement.points.count)).font(.counter(.caption)).accessibilityIdentifier("expert.points")
        Button("Undo") { viewer.measurement.undo() }.frame(minWidth: 44, minHeight: 44)
          .accessibilityIdentifier("expert.undo")
        Button("Clear") { viewer.measurement.clear() }.frame(minWidth: 44, minHeight: 44)
          .accessibilityIdentifier("expert.clear")
      }
      fact(viewer.measurement.mode.rawValue, viewer.measurement.text ?? "—")
    }
  }

  @ViewBuilder private var time: some View {
    Button(action: openTime) {
      line("Activity") { Image(systemName: "chevron.right") }
    }.accessibilityIdentifier("expert.activity")
    ForEach(data.visits.reversed()) { visit in
      Button { clock.seek(visit.start) } label: {
        fact("Scan", Date(timeIntervalSince1970: visit.start).formatted(date: .abbreviated, time: .standard))
      }
    }
  }

  private var events: some View {
    ForEach(data.events.indices.reversed(), id: \.self) { index in
      let event = data.events[index]
      Button { clock.seek(event.time) } label: {
        fact(event.text.isEmpty ? "Alert" : event.text,
          Date(timeIntervalSince1970: event.time).formatted(date: .abbreviated, time: .standard))
      }
    }
  }

  @ViewBuilder private var camera: some View {
    if let active = cameras.first(where: { $0.id == selectedCamera }) ?? cameras.first {
      ScrollView(.horizontal, showsIndicators: false) {
        HStack(spacing: 10) {
          ForEach(cameras) { sensor in
            Button { selectedCamera = sensor.id } label: {
              ZStack(alignment: .bottomLeading) {
                HexStyle.bg.frame(width: 134, height: 84)
                if let picture = pictures.first(where: { $0.id == sensor.id }) {
                  Image(uiImage: picture.image).resizable().scaledToFill().frame(width: 134, height: 84)
                }
                Text(sensor.name).padding(6).background(.black.opacity(0.65))
              }.clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
            }.accessibilityAddTraits(sensor.id == active.id ? .isSelected : [])
          }
        }
      }.padding(.vertical, 8)
      fact("Camera", active.name)
      if let kind = active.typeLabel { fact("Type", kind) }
      if let picture = pictures.first(where: { $0.id == active.id }) {
        fact("Last picture", picture.picture.date.formatted(date: .abbreviated, time: .standard))
      }
    }
  }

  @ViewBuilder private func scan(_ row: CaptureRow) -> some View {
    if row.date != .distantPast { fact("Scan", row.date.formatted(date: .abbreviated, time: .standard)) }
    if let count = details?.photos { fact("Photos", String(count)) }
    if let duration = row.details?.duration { fact("Length", CapturePhase.time(duration)) }
    if let size = details?.bytes { fact("Size", size.formatted() + " B") }
    fact("State", row.placeStatus.text)
  }

  @ViewBuilder private func improve(_ offer: ExpertOffer) -> some View {
    if let point = viewer.area {
      ImproveSheet(scanID: offer.scan, sceneID: offer.scene,
        focus: [Double(point.x), Double(point.y), Double(point.z)], preset: offer.options, submitted: close)
    } else {
      ForEach(offer.options) { option in
        fact("Improve an area", "\(option.minutes) min  \(option.price)")
      }
      Label("Select area", systemImage: "scope").frame(minHeight: 44)
    }
  }

  private struct FileKey: Equatable {
    let scan: String?
    let ready: Bool
    let cached: URL?
    let displayed: URL?
  }

  private var fileKey: FileKey {
    let ready = row.map { ModelQueue.shared.jobs[$0.id]?.phase == .ready } ?? false
    let url = row.flatMap { item in source?.cached(in: ScanSidecars(capture: item.local.directory)) }
    return FileKey(scan: row?.id, ready: ready, cached: url,
      displayed: viewer.captureID == row?.local.id ? viewer.shareURL : nil)
  }

  private func loadFiles() async {
    guard let row else { files = nil; return }
    let key = fileKey
    let result = await Task.detached(priority: .utility) {
      ExpertFiles(row, modelReady: key.ready, cached: key.cached ?? key.displayed)
    }.value
    if !Task.isCancelled { files = result }
  }

  private var request: String? {
    guard phase == .active, let row, !row.saving, !row.local.interrupted,
      let feed, row.visit?.sceneID == feed.scene, UUID(uuidString: row.id) != nil,
      viewer.captureID == row.local.id, viewer.choices.contains(.mesh), !LaunchMode.current.isUITest else { return nil }
    return row.id
  }

  private func readOffer() async {
    offer = nil
    guard let scan = request, let feed else { return }
    while !Task.isCancelled {
      do {
        let status = try await SceneHTTP.progress(scanID: scan, sceneID: feed.scene, configuration: feed.configuration)
        try Task.checkCancellation()
        if status.step == "failed" { return }
        if status.step == "ready" {
          let options = try await SceneHTTP.improveOptions(scanID: scan, sceneID: feed.scene,
            configuration: feed.configuration)
          try Task.checkCancellation()
          offer = ExpertOffer(scene: feed.scene, scan: scan, progress: status, options: options)
          return
        }
        try await Task.sleep(for: .seconds(12))
      } catch { return }
    }
  }
}
