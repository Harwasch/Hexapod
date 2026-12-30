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

  @MainActor struct AfterStopPreview: View {
    let capture: LocalCapture
    let state: AfterStop
    let viewer: PlaceViewer
    let covered: Bool
    let feed: PlaceFeed?

    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduced
    @State private var lowPower = ProcessInfo.processInfo.isLowPowerModeEnabled
    @State private var hot = PhoneModel.tooHot
    @State private var local: ScanTurntableSource?
    @State private var photos: [Int: CGImage] = [:]
    @State private var thumbnail: UIImage?
    @State private var camera = PreviewCamera()
    @State private var model: SCNScene?
    @State private var version: Int?

    private var drawing: AfterStop.Drawing {
      AfterStop.drawing(active: phase == .active, covered: covered, lowPower: lowPower,
        hot: hot, reduced: reduced || LaunchMode.current.isUITest, touched: viewer.moved, busy: ModelQueue.shared.active != nil)
    }

    private var publication: BuildStatus.Stage? {
      guard drawing != .hidden, feed != nil, !state.status.failed else { return nil }
      switch state.status.stage {
      case .first, .final, .ready: return state.status.stage
      case .upload, .align: return nil
      }
    }

    var body: some View {
      ZStack {
        HexStyle.bg
        if let model {
          TexturedView(scene: model, controls: viewer, rotate: false,
            initialOrbit: camera.focus == viewer.focus ? camera.orbit : nil, preserveOrbit: true)
            .id(viewer.focus).transition(.opacity)
        } else if let local, local.surface != .thumbnail {
          ScanTurntable(source: local, state: state, photos: photos, viewer: viewer, camera: camera,
            drawing: drawing)
            .id(viewer.focus).transition(.opacity)
        } else if let thumbnail {
          Image(uiImage: thumbnail).resizable().scaledToFit()
        } else if local != nil {
          Image(systemName: "cube").foregroundStyle(HexStyle.mute).accessibilityLabel("Model unavailable")
        }
      }
      .onReceive(NotificationCenter.default.publisher(for: ProcessInfo.thermalStateDidChangeNotification)
        .receive(on: DispatchQueue.main)) { _ in hot = PhoneModel.tooHot }
      .onReceive(NotificationCenter.default.publisher(for: .NSProcessInfoPowerStateDidChange)
        .receive(on: DispatchQueue.main)) { _ in lowPower = ProcessInfo.processInfo.isLowPowerModeEnabled }
      .task(id: drawing != .hidden && model == nil, priority: .background) {
        guard drawing != .hidden, model == nil, !capture.quarantined else { return }
        let directory = capture.directory
        if local == nil {
          let job = Task.detached(priority: .background) { ScanTurntableSource(directory: directory) }
          let result = await withTaskCancellationHandler { await job.value } onCancel: { job.cancel() }
          guard !Task.isCancelled else { return }
          local = result
        }
        guard let local else { return }
        if local.surface == .thumbnail {
          guard thumbnail == nil else { return }
          let saved = await Task.detached(priority: .background) {
            let poster = ScanSidecars(capture: directory).directory.appendingPathComponent("poster.jpg")
            return ScanTurntableSource.still(poster, size: 640) ??
              ScanTurntableSource.still(directory.appendingPathComponent("still_00000000.jpg"), size: 640)
          }.value
          if let saved { thumbnail = UIImage(cgImage: saved) }
          else { thumbnail = await CapturePreview.image(directory: directory, cache: false) }
        } else if photos.isEmpty {
          let frames = await ScanTurntableSource.images(directory: directory, path: local.path)
          if !Task.isCancelled { photos = frames }
        }
      }
      .task(id: publication, priority: .background) {
        guard let stage = publication, let feed, let scan = UUID(uuidString: capture.id),
          !LaunchMode.current.isUITest else { return }
        // Never download during transfer. The quick mesh stays up while the
        // next GLB downloads and decodes, including across a failed read.
        var emptyReads = 0
        while !Task.isCancelled {
          do {
            if let next = try await feed.builtVersion(scan: scan) {
              try Task.checkCancellation()
              if next > (version ?? 0), let scene = try await NativeMesh.download(feed: feed, version: next) {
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

    init(directory: URL) {
      let geometry = ScanPreviewGeometry(directory: directory, cache: .cachesDirectory)
      path = geometry.path
      let mesh = geometry.mesh ?? ScanMesh()
      if !mesh.faces.isEmpty, let device = MTLCreateSystemDefaultDevice(), !Task.isCancelled {
        renderer = try? ScanMeshRenderer(device: device, viewer: true)
        buffers = ScanMeshBuffers(mesh, device: device)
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
