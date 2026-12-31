#if os(iOS)
  import AVFoundation
  import Combine
  import Foundation
  import ImageIO
  import LiveSplat
  @preconcurrency import MetalKit
  @preconcurrency import SceneKit
  import SwiftUI
  import UIKit
  import simd

  /// Both meshes use the same capture coordinates. Carry the last rendered
  /// eye across the fade without sending 30 updates per second to SwiftUI.
  @MainActor final class PreviewCamera {
    var orbit: SplatOrbit?
    var focus = 0
  }

  struct ScanPoster {
    let image: UIImage?
    let reading: Bool
  }

  @MainActor struct AfterStopPreview: View {
    let capture: LocalCapture
    let state: AfterStop
    let viewer: PlaceViewer
    let covered: Bool
    let feed: PlaceFeed?
    let poster: ScanPoster
    var trace: PreviewTrace? = nil
    @State private var path: ScanPath?
    @State private var delayed = false

    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduced
    @State private var lowPower = ProcessInfo.processInfo.isLowPowerModeEnabled
    @State private var hot = PhoneModel.tooHot
    @State private var local: ScanTurntableSource?
    @State private var photos: [Int: CGImage] = [:]
    @State private var drawnFocus: Int?
    @State private var camera = PreviewCamera()
    @State private var model: SCNScene?
    @State private var version: Int?
    /// The place as it was finished before this scan. It stays until this scan is in it.
    @State private var earlier = false

    private var drawing: AfterStop.Drawing {
      AfterStop.drawing(active: phase == .active, covered: covered, lowPower: lowPower,
        hot: hot, reduced: reduced || LaunchMode.current.isUITest, touched: viewer.moved, busy: ModelQueue.shared.active != nil)
    }

    private var publication: BuildStatus.Stage? {
      drawing != .hidden && feed != nil ? state.publication : nil
    }

    /// In a place that already had a model, the new scan joins it. Alone it would stand in its
    /// own coordinates and the rest of the place would vanish.
    private func built(_ feed: PlaceFeed, version: Int) async throws -> SCNScene? {
      guard earlier else { return try await NativeMesh.download(feed: feed, version: version) }
      let parts = try await feed.snapshot().models
      guard !parts.isEmpty else { return nil }
      return try await PlaceModelScene.load(PlaceModelStore.shared.files(feed, parts)).scene
    }

    @ViewBuilder private var cover: some View {
      switch AfterStop.cover(surface: local?.surface, drawn: drawnFocus == viewer.focus,
        poster: poster.image != nil, reading: poster.reading) {
      case .picture:
        if let thumbnail = poster.image {
          Image(uiImage: thumbnail).resizable().scaledToFit()
            .frame(maxWidth: .infinity, maxHeight: .infinity).background(HexStyle.bg)
            .accessibilityLabel("Saved scan").accessibilityIdentifier("build.poster")
        }
      case .loading:
        Image("EmptyRoom").resizable().scaledToFit().frame(width: 112)
          .accessibilityLabel("Loading scan").accessibilityIdentifier("build.loading")
      case .unavailable:
        Image(systemName: "cube").foregroundStyle(HexStyle.mute).accessibilityLabel("Model unavailable")
      case .none: EmptyView()
      }
    }

    /// A static oblique projection, independent of Metal and its shader library.
    @ViewBuilder private var fallback: some View {
      if delayed, drawnFocus != viewer.focus, let path {
        let line = path.fallback(after: ScanPath.fallbackDelay, share: state.pathShare)
        if !line.isEmpty {
          Canvas { context, size in
            let projected = ScanPath.project(line, size: size)
            var stroke = Path()
            stroke.addLines(projected)
            context.stroke(stroke, with: .color(HexStyle.ink), lineWidth: 2)
            if let tip = projected.last {
              context.fill(Path(ellipseIn: CGRect(x: tip.x - 4, y: tip.y - 4, width: 8, height: 8)),
                with: .color(HexStyle.ink))
            }
          }.background(HexStyle.bg.opacity(0.6)).accessibilityLabel("Camera path")
            .accessibilityIdentifier("build.path")
        }
      }
    }

    var body: some View {
      ZStack {
        HexStyle.bg
        if let model {
          TexturedView(scene: model, controls: viewer,
            initialOrbit: camera.focus == viewer.focus && !earlier ? camera.orbit : nil, preserveOrbit: true)
            .id(viewer.focus).transition(.opacity)
        } else {
          if let local, local.surface != .thumbnail {
            let focus = viewer.focus
            GeometryReader { geometry in
              ScanTurntable(source: local, state: state, photos: photos, viewer: viewer, camera: camera,
                drawing: drawing, trace: trace) {
                withAnimation(drawing == .turning ? .easeInOut(duration: 0.25) : nil) {
                  drawnFocus = focus
                }
              }.frame(width: geometry.size.width, height: geometry.size.height).id(focus)
            }
          }
          cover.allowsHitTesting(false).transition(.opacity)
          fallback.allowsHitTesting(false).transition(.opacity)
        }
      }
      .onReceive(NotificationCenter.default.publisher(for: ProcessInfo.thermalStateDidChangeNotification)
        .receive(on: DispatchQueue.main)) { _ in hot = PhoneModel.tooHot }
      .onReceive(NotificationCenter.default.publisher(for: .NSProcessInfoPowerStateDidChange)
        .receive(on: DispatchQueue.main)) { _ in lowPower = ProcessInfo.processInfo.isLowPowerModeEnabled }
      // Preparing the first frame belongs to the scan, not to a draw cycle.
      // Covering the view pauses Metal without cancelling or restarting reduction.
      .task(id: capture.directory, priority: .userInitiated) {
        guard local == nil, !capture.quarantined else { return }
        let directory = capture.directory
        let log = trace
        log?.mark("task start")
        defer { log?.mark("task end") }
        let read = Task.detached(priority: .userInitiated) {
          log?.mark("geometry start")
          return ScanPreviewGeometry.readPath(directory)
        }
        let route = await withTaskCancellationHandler { await read.value } onCancel: { read.cancel() }
        guard !Task.isCancelled else { return }
        path = route
        log?.mark("path read")
        let job = Task.detached(priority: .userInitiated) {
          ScanTurntableSource(directory: directory, path: route, trace: log)
        }
        let result = await withTaskCancellationHandler { await job.value } onCancel: { job.cancel() }
        if !Task.isCancelled { local = result }
      }
      .task(id: capture.directory) {
        do { try await Task.sleep(for: .seconds(ScanPath.fallbackDelay)) } catch { return }
        if drawnFocus == nil { delayed = true }
      }
      .task(id: drawing != .hidden && local != nil && model == nil, priority: .utility) {
        guard drawing != .hidden, model == nil, let local, local.surface != .thumbnail,
          photos.isEmpty else { return }
        let frames = await ScanTurntableSource.images(directory: capture.directory, path: local.path)
        if !Task.isCancelled { photos = frames }
      }
      .task(id: feed?.scene) {
        // From disk only: nothing may compete with the upload that is still running.
        guard model == nil, let feed, !LaunchMode.current.isUITest,
          let parts = await PlaceModelStore.shared.saved(feed.scene),
          let files = try? await PlaceModelStore.shared.files(feed, parts),
          let place = try? await PlaceModelScene.load(files), !Task.isCancelled, model == nil else { return }
        earlier = true
        withAnimation(drawing == .turning ? .easeInOut(duration: 0.35) : nil) { model = place.scene }
      }
      .task(id: publication, priority: .background) {
        guard let stage = publication, let feed, let scan = UUID(uuidString: capture.id),
          !LaunchMode.current.isUITest else { return }
        // Never download during transfer. The quick mesh stays up while the
        // next GLB downloads and decodes, including across a failed read.
        var emptyReads = 0
        while !Task.isCancelled {
          do {
            let published = try await feed.builtVersion(scan: scan)
            if published == nil, model == nil {
              let parts = try await feed.snapshot().models
              if !parts.isEmpty {
                let place = try await PlaceModelScene.load(PlaceModelStore.shared.files(feed, parts))
                try Task.checkCancellation()
                if model == nil { earlier = true; model = place.scene }
              }
            }
            if let next = published {
              try Task.checkCancellation()
              if next > (version ?? 0), let scene = try await built(feed, version: next) {
                try Task.checkCancellation()
                withAnimation(drawing == .turning ? .easeInOut(duration: 0.35) : nil) {
                  model = scene
                  version = next
                }
              }
              if stage == .ready && version == next { return }
            }
          } catch { if Task.isCancelled { return } }
          if stage == .ready {
            emptyReads += 1
            if emptyReads == 3 { return }
          }
          do { try await Task.sleep(for: .seconds(10)) } catch { return }
        }
      }
    }
  }

  /// CPU reduction, GPU resource creation and image sampling all run off
  /// the UI actor. No writer, queue lock or recording session is involved.
  final class ScanTurntableSource: Sendable {
    let path: ScanPath
    let surface: AfterStop.Surface
    let renderer: ScanMeshRenderer?
    let buffers: ScanMeshBuffers?
    let room: RoomCutaway
    let center: SIMD3<Float>
    let radius: Float

    init(directory: URL, path: ScanPath, trace: PreviewTrace?) {
      let geometry = ScanPreviewGeometry(directory: directory, cache: .cachesDirectory, path: path)
      trace?.mark("geometry end")
      self.path = path
      let mesh = geometry.mesh ?? ScanMesh()
      if !mesh.faces.isEmpty, let device = MTLCreateSystemDefaultDevice(), !Task.isCancelled {
        trace?.mark("shader library start")
        renderer = try? ScanMeshRenderer(device: device, viewer: true)
        trace?.mark("shader library end")
        trace?.mark("buffers start")
        buffers = ScanMeshBuffers(mesh, device: device)
        trace?.mark("buffers end")
      } else {
        renderer = nil
        buffers = nil
      }
      surface = AfterStop.surface(mesh: renderer != nil && buffers != nil, path: !path.points.isEmpty)
      room = RoomCutaway(mesh: mesh)
      let points = surface == .mesh ? mesh.vertices : path.points.map(\.position)
      var low = points.first ?? .zero, high = low
      for p in points { low = simd_min(low, p); high = simd_max(high, p) }
      center = (low + high) / 2
      radius = max(0.15, simd_distance(low, high) / 2)
    }

    static func still(_ file: URL, size: Int) -> CGImage? {
      let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceThumbnailMaxPixelSize: size, kCGImageSourceCreateThumbnailWithTransform: true]
      guard let source = CGImageSourceCreateWithURL(file as CFURL, nil) else { return nil }
      return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    }

    static func images(directory: URL, path: ScanPath) async -> [Int: CGImage] {
      let movie = directory.appendingPathComponent("rgb.mov")
      let video = FileManager.default.fileExists(atPath: movie.path)
      let generator = AVAssetImageGenerator(asset: AVURLAsset(url: movie))
      generator.appliesPreferredTrackTransform = true
      generator.maximumSize = CGSize(width: 64, height: 64)
      var result = [Int: CGImage]()
      for i in path.photos {
        if Task.isCancelled { break }
        let point = path.points[i]
        if video {
          let time = CMTime(seconds: point.seconds, preferredTimescale: 600)
          result[i] = try? await generator.image(at: time).image
        } else {
          let name = String(format: "still_%08d.jpg", point.index)
          result[i] = still(directory.appendingPathComponent(name), size: 64)
        }
      }
      return result
    }
  }
#endif
