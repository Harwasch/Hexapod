import Foundation
import SwiftUI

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
  @State private var previews = GalleryPreviews()

  var body: some View {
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
            tile(place, height: other, hero: false)
          }
        }
      }
    }
  }

  private func tile(_ place: ScanPlace, height: CGFloat, hero: Bool) -> some View {
    PlaceTile(registry: registry, place: place, zoom: zoom, height: height,
      hero: hero, previews: $previews,
      live: live(place), open: { open(place) })
      .id(place.latest?.id ?? place.server.first?.id).id(place.id)
  }
}

@MainActor private struct PlaceTile: View {
  let registry: PieceRegistry
  let place: ScanPlace
  let zoom: Namespace.ID
  let height: CGFloat
  let hero: Bool
  @Binding var previews: GalleryPreviews
  let live: Bool
  let open: () -> Void
  @State private var refreshed: CaptureRow?
  @State private var visible = false
  @State private var meshBytes: Int?
  private var preview: Bool { PlaceStatus.previewMesh(visible: visible, bytes: meshBytes) }

  var body: some View {
    let latest = refreshed ?? place.latest
    let date = latest?.date ?? place.server.first?.startedAt
    let state = place.caption(latest, status: { $0.placeStatus })
    Button(action: open) {
      VStack(spacing: 6) {
        HexStyle.bg.overlay {
          if let latest {
            if latest.local.interrupted && !latest.saving { interruptedIcon }
            else if preview && ModelQueue.shared.active == nil && previews.includes(place.id) {
              ScanViewer(capture: latest.local, source: nil, embedded: true, poster: true)
                .allowsHitTesting(false).accessibilityHidden(true)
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
    .accessibilityValue(place.summary(live ? "Live" : state.title(date: date)))
    .contextMenu { if let latest { ScanShares(row: latest, registry: registry) } }
    .onScrollVisibilityChange(threshold: 0.1) { visible = $0 }
    .onAppear { previews.update(place.id, visible: preview) }
    .onChange(of: preview) { _, ready in previews.update(place.id, visible: ready) }
    .onDisappear { previews.update(place.id, visible: false) }
    .task(id: latest?.id) {
      // Only visible cards mount a small local mesh. No network or splat work.
      guard let latest, !latest.saving, !latest.local.interrupted else { return }
      let url = ScanSidecars(capture: latest.local.directory).meshURL
      meshBytes = await Task.detached(priority: .utility) {
        try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize
      }.value
    }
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
