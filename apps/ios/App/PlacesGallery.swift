import Foundation
import SwiftUI
import UIKit

@MainActor struct PlacesGallery: View {
  let registry: PieceRegistry
  let places: [ScanPlace]
  let zoom: Namespace.ID
  let lastTile: ScanPlace.ID?
  let loaded, unavailable, offline, home, canScan, needsSignIn: Bool
  let settings: (() -> Void)?
  let back: () -> Void
  let live: (ScanPlace) -> Bool
  let scan: () -> Void
  let reload: @MainActor () async -> Void
  let open: (ScanPlace) -> Void
  @Environment(\.scenePhase) private var phase
  @State private var visibleIDs = Set<ScanPlace.ID>()
  @State private var pictures = [GalleryRequest: UIImage]()
  /// Finished textured models. They win over the phone's own grey scan.
  @State private var models = [ScanPlace.ID: UIImage]()

  private struct ModelLoad: Equatable {
    let places: [ScanPlace.ID]
    let canDraw, offline: Bool
  }

  private struct PreviewLoad: Equatable {
    let rooms: [GalleryRequest]
    let canDraw: Bool
    // Launch recovery can restore a mesh without changing the visible rooms.
    let revision: Int
  }

  var body: some View {
    let requests = PreviewLoad(rooms: phase == .active ? GalleryRequest.ordered(places, visible: visibleIDs) : [],
      canDraw: ModelQueue.shared.active == nil, revision: CaptureUploadQueue.shared.uploadRevision)
    GeometryReader { geometry in
      let size = geometry.size
      VStack(spacing: 0) {
        header
        if needsSignIn {
          HistorySignIn(registry: registry, reload: reload)
        } else if unavailable || offline {
          Button { Task { await reload() } } label: {
            Label(offline ? "Offline" : "Retry", systemImage: "arrow.clockwise").frame(minHeight: 44)
          }.accessibilityLabel("Reload captures")
        }
        if places.isEmpty {
          Spacer()
          if loaded || unavailable {
            VStack(spacing: 32) {
              Image("EmptyRoom").resizable().scaledToFit()
                .frame(width: size.width * 0.84).accessibilityHidden(true)
              if canScan { PlaceScanButton(round: false, scan: scan) }
            }
          } else {
            ProgressView().tint(HexStyle.ink).accessibilityIdentifier("places.loading")
          }
          Spacer()
          Spacer().frame(height: 44)
        } else {
          ScrollViewReader { reader in
            ScrollView {
              collection(size)
                .frame(minHeight: places.count == 1 ? max(0, size.height - 168) : 0)
                .padding(.horizontal, 16).padding(.top, 20).padding(.bottom, canScan ? 56 : 20)
            }.scrollIndicators(.hidden).refreshable { await reload() }
              .onAppear {
                if let lastTile { reader.scrollTo(lastTile) }
              }
          }
          .safeAreaInset(edge: .bottom, spacing: 0) {
            if canScan {
              PlaceScanButton(round: false, scan: scan)
                .padding(.top, 10).padding(.bottom, 22).frame(maxWidth: .infinity)
                .background(HexStyle.bg)
                .overlay(alignment: .top) {
                  LinearGradient(colors: [.clear, HexStyle.bg], startPoint: .top, endPoint: .bottom)
                    .frame(height: 44).offset(y: -44).allowsHitTesting(false)
                }
            }
          }
        }
      }.frame(maxWidth: .infinity).buttonStyle(.plain)
    }
    // The person is looking at these tiles. As background work they never came on a busy machine.
    .task(id: modelLoad, priority: .userInitiated) { await loadModels(modelLoad) }
    .task(id: loaded && !offline && !unavailable && !needsSignIn ? places.map(\.id) : nil) {
      guard loaded, !offline, !unavailable, !needsSignIn, !LaunchMode.current.isUITest else { return }
      let scenes = Set(places.compactMap { place -> UUID? in
        guard case .scene(let id) = place.id else { return nil }
        return id
      })
      await PlaceModelStore.shared.keep(scenes)
    }
    .task(id: requests, priority: .userInitiated) {
      guard phase == .active, !Task.isCancelled else { return }
      let needed = Set(requests.rooms)
      pictures = pictures.filter { needed.contains($0.key) }
      for request in requests.rooms where pictures[request] == nil {
        guard !Task.isCancelled else { return }
        let data = await GalleryPreviews.shared.picture(request.directories, cache: .cachesDirectory,
          canDraw: requests.canDraw, draw: GalleryRenderer.draw)
        guard !Task.isCancelled else { return }
        if let data { pictures[request] = UIImage(data: data) }
      }
    }
  }

  private var modelLoad: ModelLoad {
    #if DEBUG
      let allowed = !LaunchMode.current.isUITest || PlaceBoards.enabled
    #else
      let allowed = true
    #endif
    let wanted = phase == .active && allowed
      ? places.map(\.id).filter { $0 == places.first?.id || visibleIDs.contains($0) } : []
    return ModelLoad(places: wanted, canDraw: ModelQueue.shared.active == nil, offline: offline)
  }

  /// A saved picture shows at once. Then look for a newer model, the first place first,
  /// again every minute while Places is open.
  private func loadModels(_ load: ModelLoad) async {
    let store = PlaceModelStore.shared
    #if DEBUG
      if PlaceBoards.enabled {
        for id in load.places where models[id] == nil {
          guard load.canDraw, let board = PlaceBoards.models(id),
            let files = try? await store.files(board.feed, board.parts),
            let picture = await PlaceModelScene.picture(files) else { continue }
          models[id] = UIImage(data: picture)
        }
        return
      }
    #endif
    let feeds = load.places.compactMap { id in
      PlaceFeed(place: id, configuration: registry.configuration).map { (id, $0) }
    }
    for (id, feed) in feeds where models[id] == nil {
      if let data = await store.picture(feed.scene) { models[id] = UIImage(data: data) }
    }
    guard load.canDraw, !load.offline else { return }
    while !Task.isCancelled && !feeds.isEmpty {
      for (id, feed) in feeds {
        guard !Task.isCancelled else { return }
        switch await store.card(feed, draw: PlaceModelScene.picture) {
        case .picture(let data): models[id] = UIImage(data: data)
        case .none: models[id] = nil
        case .unchanged: break
        }
      }
      do { try await Task.sleep(for: .seconds(60)) } catch { return }
    }
  }

  private var simulated: Bool { places.contains(where: \.simulated) || UIFixtureLaunch.active }

  private var header: some View {
    VStack(spacing: 4) {
      HStack(spacing: 9) {
        if home {
          Image("PlaceMark").accessibilityHidden(true)
          Text("Teloverse").font(.instrument(.title, strong: true)).tracking(-1.2)
            .lineLimit(1).minimumScaleFactor(0.65).accessibilityLabel("Teloverse, Places")
          Spacer(minLength: 0)
          if simulated { SimulatedTag() }
          Button { settings?() } label: {
            if case .signedIn(let email, _) = PhoneAccount.shared.step, let initial = email.first {
              Text(String(initial).uppercased()).font(.instrument(.label, strong: true))
                .frame(width: 44, height: 44).cameraGlass()
            } else { RoundIcon(symbol: "gearshape") }
          }.accessibilityLabel("Settings").accessibilityIdentifier("home.settings")
        } else {
          Button(action: back) { RoundIcon(symbol: "arrow.left") }
            .accessibilityLabel("Camera").accessibilityIdentifier("captures.back")
          Text("Places").placeTitle()
          Spacer()
          if simulated { SimulatedTag() }
          NavigationLink { GlobeScreen(registry: registry) } label: {
            RoundIcon(symbol: "map")
          }.accessibilityLabel("Map").accessibilityIdentifier("places.map")
        }
      }
    }.padding(.horizontal, 16)
  }

  private func collection(_ size: CGSize) -> some View {
    let count = places.count
    let gap: CGFloat = count == 4 ? 6 : 12
    let columns = count == 2 ? 1 : count == 4 ? 3 : 2
    let spacing = min(size.height * 0.04, 34)
    let first = count == 1 ? size.width * 0.92 : min(size.width * 0.88, size.height * 0.43)
    let other = count == 2 ? min(size.width * 0.60, size.height * 0.24)
      : count == 4 ? min(size.width * 0.37, size.height * 0.28)
      : min(size.width * 0.47, size.height * 0.32)
    return VStack(spacing: spacing) {
      if let hero = places.first {
        tile(hero, height: first, hero: true).accessibilityIdentifier("places.hero")
      }
      if count > 1 {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: gap), count: columns),
          spacing: spacing) {
          ForEach(places.dropFirst()) { place in
            tile(place, height: place.empty ? min(150, other) : other, hero: false)
          }
        }
      }
    }
  }

  private func tile(_ place: ScanPlace, height: CGFloat, hero: Bool) -> some View {
    PlaceTile(registry: registry, place: place, zoom: zoom, height: height,
      hero: hero, picture: models[place.id] ?? pictures[GalleryRequest(place)],
      visibility: { visible in
        if visible { visibleIDs.insert(place.id) }
        else { visibleIDs.remove(place.id) }
      }, live: live(place), open: { open(place) })
      .id(place.latest?.id ?? place.server.first?.id).id(place.id)
  }
}

@MainActor private struct PlaceTile: View {
  let registry: PieceRegistry
  let place: ScanPlace
  let zoom: Namespace.ID
  let height: CGFloat
  let hero: Bool
  let picture: UIImage?
  let visibility: (Bool) -> Void
  let live: Bool
  let open: () -> Void
  @State private var refreshed: CaptureRow?
  @State private var visible = false

  var body: some View {
    let latest = refreshed ?? place.latest
    let date = latest?.date ?? place.server.first?.startedAt
    let state = place.caption(latest, status: { $0.placeStatus })
    let summary = place.summary(live ? "Live" : state.title(date: date))
    Button(action: open) {
      VStack(spacing: 6) {
        HexStyle.bg.overlay {
          let interrupted = latest.map { $0.local.interrupted && !$0.saving } ?? false
          if let picture {
            Image(uiImage: picture).resizable().scaledToFit().accessibilityHidden(true)
              .overlay(alignment: .topTrailing) { if interrupted { interruptedIcon } }
          } else if let latest {
            if interrupted && visible {
              IncompletePicture(directory: latest.local.directory)
            } else if visible {
              CaptureThumbnail(video: latest.video, cache: !latest.saving)
                .clipShape(RoundedRectangle(cornerRadius: HexStyle.large))
            }
          } else { PlacePlaceholder(empty: place.server.isEmpty) }
        }.frame(height: max(60, height - (hero ? 62 : 52))).clipped().matchedGeometryEffect(id: place.id, in: zoom)
        VStack(spacing: 4) {
          Text(place.displayName).placeTitle(hero ? .title : .label)
          PlaceCaption(status: state, date: date, live: live, hero: hero)
        }
      }.frame(minHeight: height)
        .contentShape(Rectangle())
    }
    .accessibilityLabel(place.displayName)
    .accessibilityValue(LaunchMode.current.showBuild && picture != nil ? summary + ", Model preview" : summary)
    .contextMenu { if let latest { ScanShares(row: latest, registry: registry) } }
    .onScrollVisibilityChange(threshold: 0.01) { visible = $0 }
    .onAppear { visibility(visible) }
    .onChange(of: visible) { _, shown in visibility(shown) }
    .onDisappear { visibility(false) }
    .modifier(PlaceRefresh(row: place.latest, registry: registry, refreshed: $refreshed))
  }
}

@MainActor struct PlaceRefresh: ViewModifier {
  let row: CaptureRow?
  let registry: PieceRegistry
  var retry = 0
  @Binding var refreshed: CaptureRow?
  @Environment(\.scenePhase) private var phase

  private struct Read: Equatable {
    let id: String?
    let revision, retry: Int
  }

  func body(content: Content) -> some View {
    let key = Read(id: row?.id, revision: CaptureUploadQueue.shared.uploadRevision, retry: retry)
    return content.task(id: phase == .active ? key : nil) {
      guard phase == .active, var capture = row, !capture.local.interrupted else { return }
      #if DEBUG
        if PlaceBoards.enabled { return }
      #endif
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

@MainActor extension CaptureRow {
  func transfer(backgrounded: Bool) -> UploadPresentation {
    #if DEBUG
      if PlaceBoards.enabled { return UploadPresentation(local.upload, starting: false, waiting: false) }
    #endif
    return CaptureUploadQueue.shared.presentation(for: local, backgrounded: backgrounded)
  }

  var placeStatus: PlaceStatus {
    PlaceStatus.scan(self, job: ModelQueue.shared.jobs[id], upload: transfer(backgrounded: false),
      issue: CaptureUploadQueue.shared.issues[id])
  }
}

extension ScanPlace {
  func summary(_ state: String) -> String {
    let count = scans.count + server.count
    return "\(state), \(count) \(count == 1 ? "scan" : "scans")"
  }
}

struct PlaceCaption: View {
  let status: PlaceStatus
  let date: Date?
  let live: Bool
  var hero = false
  var header = false
  var body: some View {
    HStack(spacing: 7) {
      if live {
        Circle().fill(HexStyle.live).frame(width: 8, height: 8)
          .accessibilityLabel("Live").accessibilityIdentifier("place.live")
        if !header { Text("Live") }
      } else if !status.word.isEmpty {
        VStack(spacing: 3) {
          Text(status.title(date: date)).monospacedDigit()
          if let progress = status.fraction {
            Capsule().fill(HexStyle.line).frame(width: 48, height: 2)
              .overlay(alignment: .leading) {
                Capsule().fill(HexStyle.ink).frame(width: 48 * CGFloat(progress))
              }
          }
        }
      }
    }.font(.instrument(hero ? .body : .caption)).foregroundStyle(HexStyle.mute)
  }
}

struct RoomThumbnail: View {
  var body: some View {
    Image("EmptyRoom").resizable().scaledToFit().frame(maxWidth: 92).padding(8)
  }
}

struct PlacePlaceholder: View {
  let empty: Bool
  var body: some View {
    if empty {
      Image("EmptyRoom").resizable().scaledToFit().padding(.horizontal, 30)
        .accessibilityLabel("No scans")
    } else {
      RoomThumbnail().accessibilityLabel("No picture")
    }
  }
}

@MainActor struct HistorySignIn: View {
  let registry: PieceRegistry
  let reload: @MainActor () async -> Void

  var body: some View {
    NavigationLink {
      SettingsScreen(registry: registry, showAccount: true)
        .onDisappear { Task { await reload() } }
    } label: {
      Label("Sign in", systemImage: "person.crop.circle")
        .padding(.horizontal, 16).frame(minHeight: 44).cameraGlass()
    }.accessibilityIdentifier("places.signIn")
  }
}
