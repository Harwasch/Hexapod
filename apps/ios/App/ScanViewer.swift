#if os(iOS)
  import Foundation
  import LiveSplat
  import QuartzCore
  import os
  import UIKit
  @preconcurrency import GLTFKit2
  @preconcurrency import SceneKit
  @preconcurrency import MetalKit
  import SwiftUI
  import Upload
  import simd

  private struct NativeMesh: @unchecked Sendable {
    let value: GLTFAsset
    static func load(_ url: URL) async throws -> Self {
      try await withCheckedThrowingContinuation { continuation in
        GLTFAsset.load(with: url, options: [:]) { _, status, asset, error, _ in
          if status == .complete, let asset {
            continuation.resume(returning: NativeMesh(value: asset))
          } else if let error {
            continuation.resume(throwing: error)
          }
        }
      }
    }
  }

  @MainActor struct ScanViewer: View {
    let capture: LocalCapture
    let source: ViewerSource?
    var embedded = false
    var poster = false
    var preferSplat = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var choice: Layer?
    @State private var focus = 0
    @State private var fallback: UIImage?
    private enum Layer { case mesh, phone, cloud }
    private var files: ScanSidecars { ScanSidecars(capture: capture.directory) }
    private var phone: Bool { ModelQueue.shared.jobs[capture.id]?.phase == .ready }
    private var layer: Layer { choice ?? (source != nil ? .cloud : phone ? .phone : .mesh) }
    private var cloudFile: URL? { source?.cached(in: files) }
    private var shareURL: URL? {
      if layer == .phone { return files.model }
      if layer == .cloud, !failed, let cloudFile, FileManager.default.fileExists(atPath: cloudFile.path) { return cloudFile }
      return nil
    }
    @Environment(\.dismiss) private var dismiss
    @State private var textured: SCNScene?
    @State private var scene: ViewerScene?
    @State private var cutaway = false
    @State private var loading = true
    @State private var retry = 0
    @State private var failed = false

    var body: some View {
      ZStack {
        Color.black.ignoresSafeArea()
        if let textured {
          TexturedView(scene: textured, rotate: poster && !reduceMotion && !LaunchMode.current.isUITest)
            .id(focus).ignoresSafeArea()
        } else if let scene {
          OrbitView(scene: scene, cutaway: cutaway) {
            guard self.scene?.id == scene.id else { return }
            failed = true
            let url = ScanSidecars(capture: capture.directory).meshURL
            Task {
              let fallback = await Task.detached { try? ViewerScene(meshURL: url) }.value
              if self.scene?.id == scene.id { self.scene = fallback }
            }
          }
            .id("\(scene.id)-\(focus)").ignoresSafeArea()
        } else if let fallback {
          Image(uiImage: fallback).resizable().scaledToFit()
        }
        if loading && scene == nil && !poster { ProgressView() }
        if !embedded {
        VStack {
          HStack {
            Button {
              dismiss()
            } label: {
              Image(systemName: "xmark")
            }
            .accessibilityLabel("Close").accessibilityIdentifier("viewer.close")
            Spacer()
            if capture.isSimulated { Text("Simulated").font(.caption.bold()) }
            if let shareURL {
              ShareLink(item: shareURL) { Image(systemName: "square.and.arrow.up") }
                .accessibilityLabel("Share model")
            } else if let scene {
              Image(systemName: scene.isCloud ? "cloud.fill" : "cube")
                .accessibilityLabel(scene.isCloud ? "Cloud splat" : "LiDAR mesh")
            }
            Spacer()
            if loading && scene != nil { ProgressView() }
            if failed {
              Button {
                retry += 1
              } label: {
                if capture.isModel {
                  Image(systemName: "arrow.clockwise").foregroundStyle(.red)
                } else { Image(systemName: "arrow.clockwise") }
              }
              .accessibilityLabel("Retry")
            }
            Button {
              cutaway.toggle()
            } label: {
              Image(systemName: cutaway ? "house.fill" : "house")
                .foregroundStyle(cutaway ? HexStyle.teal : .white)
            }
            .disabled(textured != nil || scene?.room.slabs.isEmpty != false)
            .accessibilityLabel("Cutaway").accessibilityValue(cutaway ? "On" : "Off")
            .accessibilityIdentifier("viewer.cutaway")
          }
          .buttonStyle(.bordered).buttonBorderShape(.circle).controlSize(.large)
          .padding()
          Spacer()
          HStack(spacing: 16) {
            if FileManager.default.fileExists(atPath: files.meshURL.path) {
              select(.mesh, "triangle", "LiDAR")
            }
            if phone { select(.phone, "iphone", "Phone model") }
            if source != nil { select(.cloud, "cloud", "Cloud") }
            Button { focus += 1 } label: { Image(systemName: "scope").instrument() }
              .accessibilityLabel("Focus")
          }.padding(10).background(.regularMaterial, in: Capsule()).padding()
        }
        }
      }
      .foregroundStyle(.white)
      .accessibilityElement(children: .contain).accessibilityIdentifier("viewer.screen")
      .task(id: ViewerLoadKey(url: cloudFile, layer: layer, retry: retry)) {
        loading = true
        failed = false
        defer { if !Task.isCancelled { loading = false } }
        textured = nil
        let needsMesh = layer == .mesh || (layer == .cloud && source?.format == .splat)
        if !needsMesh || scene?.isCloud == true { scene = nil }
        let files = ScanSidecars(capture: capture.directory)
        let url = files.meshURL
        if needsMesh && scene == nil {
          let local = await Task.detached(priority: .userInitiated) {
            try? ViewerScene(meshURL: url)
          }.value
          guard !Task.isCancelled else { return }
          scene = local
        }
        if scene == nil && !capture.quarantined { fallback = await CapturePreview.image(directory: capture.directory) }
        guard !Task.isCancelled else { return }
        do {
          if layer == .phone {
            let model = files.model
            let loaded = try await Task.detached { try SceneAsset(url: model) }.value
            try Task.checkCancellation()
            textured = loaded.scene
            return
          }
          if preferSplat, source == nil, let result = capture.phoneSplat, !LaunchMode.current.isUITest {
            let file = result.url(for: capture)
            let cache = files.directory.appendingPathComponent("phone.lod")
            let local = try await Task.detached(priority: .userInitiated) {
              try ViewerScene.phone(file, cache: cache)
            }.value
            try Task.checkCancellation()
            scene = local
            return
          }
          guard layer == .cloud, let source else {
            failed = scene == nil
            return
          }
          if source.format == .model {
            let glb = try await source.asset(in: files, refresh: retry > 0)
            let asset = try await NativeMesh.load(glb)
            try Task.checkCancellation()
            textured = GLTFSCNSceneSource(asset: asset.value).defaultScene
            if textured == nil { throw LiveSplatError.unavailable }
            try? source.rememberModel(in: files)
            return
          }
          let cloud = try await ViewerScene.cloud(source, room: scene?.room, files: files, refresh: retry > 0)
          try Task.checkCancellation()
          scene = cloud
          if cloud.room.slabs.isEmpty { cutaway = false }
        } catch {
          guard !Task.isCancelled else { return }
          failed = true
          if layer == .cloud, source?.format == .model {
            UploadDiagnostics.record(error, in: capture.uploadDirectory, captureID: capture.id, phase: .refine)
            if phone {
              let local = await Task.detached { try? SceneAsset(url: files.model) }.value
              if !Task.isCancelled { textured = local?.scene }
            }
          }
        }
      }
    }
    private func select(_ value: Layer, _ symbol: String, _ title: String) -> some View {
      Button { choice = value; retry = 0 } label: {
        Image(systemName: symbol).instrument().foregroundStyle(layer == value ? HexStyle.amber : .white)
      }.accessibilityLabel(title).accessibilityAddTraits(layer == value ? .isSelected : [])
    }
    private struct ViewerLoadKey: Equatable {
      let url: URL?
      let layer: Layer
      let retry: Int
    }
  }

  private struct SceneAsset: @unchecked Sendable {
    let scene: SCNScene
    init(url: URL) throws {
      let info = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
      guard info.isRegularFile == true, info.isSymbolicLink != true, let bytes = info.fileSize,
        ModelQueue.validModel(url) else { throw LiveSplatError.invalidFrame }
      try PhoneModel.require(available: Int(os_proc_available_memory()) - bytes, hot: PhoneModel.tooHot)
      scene = try SCNScene(url: url, options: nil)
    }
  }

  /// Both textured formats use the same orbit math and gestures as the Metal viewer.
  @MainActor private struct TexturedView: UIViewRepresentable {
    let scene: SCNScene
    let rotate: Bool
    func makeCoordinator() -> Controller { Controller() }
    func makeUIView(context: Context) -> SCNView {
      let view = SCNView(frame: .zero)
      view.backgroundColor = .clear
      view.autoenablesDefaultLighting = true
      view.isAccessibilityElement = true
      view.accessibilityLabel = "Textured model"
      view.accessibilityIdentifier = "viewer.canvas"
      let owner = context.coordinator
      let drag = UIPanGestureRecognizer(target: owner, action: #selector(Controller.drag(_:)))
      let zoom = UIPinchGestureRecognizer(target: owner, action: #selector(Controller.zoom(_:)))
      let tap = UITapGestureRecognizer(target: owner, action: #selector(Controller.focus(_:)))
      tap.numberOfTapsRequired = 2
      for gesture in [drag, zoom, tap] { view.addGestureRecognizer(gesture) }
      return view
    }
    func updateUIView(_ view: SCNView, context: Context) {
      context.coordinator.configure(view, scene: scene, rotate: rotate)
    }
    static func dismantleUIView(_ view: SCNView, coordinator: Controller) {
      coordinator.stop()
      view.scene = nil
    }

    @MainActor final class Controller: NSObject {
      let node = SCNNode()
      weak var view: SCNView?
      private var orbit = SplatOrbit()
      private var timer: CADisplayLink?
      func configure(_ view: SCNView, scene: SCNScene, rotate: Bool) {
        self.view = view
        if view.scene !== scene {
          node.removeFromParentNode()
          view.scene = scene
          let sphere = scene.rootNode.boundingSphere
          orbit.center = SIMD3(sphere.center.x, sphere.center.y, sphere.center.z)
          orbit.distance = max(0.1, sphere.radius * 3)
          orbit.pitch = 0.32
          let camera = SCNCamera()
          camera.fieldOfView = 55
          camera.automaticallyAdjustsZRange = true
          node.camera = camera
          scene.rootNode.addChildNode(node)
          view.pointOfView = node
          apply()
        }
        if !rotate { stop() }
        else if timer == nil {
          let link = CADisplayLink(target: self, selector: #selector(tick))
          link.preferredFramesPerSecond = 20
          link.add(to: .main, forMode: .common)
          timer = link
        }
      }
      func stop() { timer?.invalidate(); timer = nil }
      @objc private func tick() { orbit.yaw += 0.006; apply() }
      func apply() {
        let p = orbit.pose
        node.simdTransform = simd_float4x4(columns: (
          SIMD4(p[0],p[4],p[8],0), SIMD4(p[1],p[5],p[9],0),
          SIMD4(p[2],p[6],p[10],0), SIMD4(p[3],p[7],p[11],1)))
      }
      @objc func drag(_ gesture: UIPanGestureRecognizer) {
        guard let view else { return }
        let delta = gesture.translation(in: view)
        gesture.setTranslation(.zero, in: view)
        if gesture.numberOfTouches > 1 {
          orbit.pan(x: Float(delta.x), y: Float(delta.y), viewportHeight: Float(view.bounds.height), focal: 1.9)
        } else { orbit.drag(x: Float(delta.x), y: Float(delta.y)) }
        apply()
      }
      @objc func zoom(_ gesture: UIPinchGestureRecognizer) {
        orbit.zoom(factor: Float(gesture.scale))
        gesture.scale = 1
        apply()
      }
      @objc func focus(_ gesture: UITapGestureRecognizer) {
        guard let view, let hit = view.hitTest(gesture.location(in: view), options: nil).first else { return }
        let p = hit.worldCoordinates
        orbit.center = SIMD3(p.x, p.y, p.z)
        orbit.distance = max(0.1, simd_distance(node.simdPosition, orbit.center) * 0.65)
        apply()
      }
    }
  }

  /// Keep the mapped tree for chunk staging and full-resolution picking.
  private final class ViewerScene: Sendable {
    enum Content: Sendable {
      case mesh(ScanMeshRenderer, ScanMeshBuffers, ScanMesh)
      case splat(SavedSplatRenderer, SplatTree)
    }
    let id = UUID()
    let content: Content
    let room: RoomCutaway
    let center: SIMD3<Float>
    let radius: Float
    var isCloud: Bool {
      if case .splat = content { return true }
      return false
    }

    init(meshURL: URL) throws {
      let info = try meshURL.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
      guard info.isRegularFile == true, info.isSymbolicLink != true,
        let bytes = info.fileSize, (1...ScanMesh.maximumEncodedBytes).contains(bytes)
      else { throw LiveSplatError.invalidFrame }
      let mesh = try ScanMesh(data: Data(contentsOf: meshURL, options: .alwaysMapped))
      guard let device = MTLCreateSystemDefaultDevice(),
        let buffers = ScanMeshBuffers(mesh, opacity: [], device: device)
      else {
        throw LiveSplatError.unavailable
      }
      content = .mesh(try ScanMeshRenderer(device: device, viewer: true), buffers, mesh)
      room = RoomCutaway(mesh: mesh)
      var low = mesh.vertices[0]
      var high = low
      for vertex in mesh.vertices {
        low = simd_min(low, vertex)
        high = simd_max(high, vertex)
      }
      center = (low + high) / 2
      radius = max(0.15, simd_distance(low, high) / 2)
    }

    private init(splat: SplatTree, alignedRoom: RoomCutaway?) throws {
      content = .splat(try SavedSplatRenderer(tree: splat), splat)
      center = splat.center
      radius = splat.radius
      room = alignedRoom ?? RoomCutaway(mesh: ScanMesh())
    }

    static func phone(_ file: URL, cache: URL) throws -> ViewerScene {
      let data = try Data(contentsOf: file, options: .alwaysMapped)
      let tree = try SplatTree.open(data: data, cloud: nil, cache: cache)
      return try ViewerScene(splat: tree, alignedRoom: nil)
    }

    // Published PLY may be gigabytes. Download to disk and map only for ingestion.
    static func cloud(_ source: ViewerSource, room: RoomCutaway?, files: ScanSidecars, refresh: Bool) async throws -> ViewerScene {
      let metadata = try? await URLSession.shared.data(from: source.catalog)
      let frame = CloudSplatFrame(catalog: metadata?.0)
      try Task.checkCancellation()
      let file = try await source.asset(in: files, refresh: refresh)
      let cache = files.splatCache
      let data = try Data(contentsOf: file, options: .alwaysMapped)
      let splat = try SplatTree.open(data: data, cloud: frame, cache: cache)
      try Task.checkCancellation()
      return try ViewerScene(splat: splat, alignedRoom: frame.aligned ? room : nil)
    }
  }

  /// Gestures project the last completed order. Sort completion wakes the paused view.
  @MainActor private struct OrbitView: UIViewRepresentable {
    let scene: ViewerScene
    let cutaway: Bool
    let onFailure: @MainActor () -> Void
    func makeCoordinator() -> Coordinator { Coordinator(scene: scene, onFailure: onFailure) }
    func makeUIView(context: Context) -> MTKView {
      let view = MTKView(frame: .zero, device: MTLCreateSystemDefaultDevice())
      view.colorPixelFormat = .bgra8Unorm
      view.preferredFramesPerSecond = 60
      view.isPaused = true
      view.enableSetNeedsDisplay = true
      view.isAccessibilityElement = true
      view.accessibilityLabel = "3D scan"
      let controller = context.coordinator
      controller.view = view
      controller.queue = view.device?.makeCommandQueue()
      view.delegate = controller
      let orbit = UIPanGestureRecognizer(
        target: controller, action: #selector(Coordinator.drag(_:)))
      orbit.maximumNumberOfTouches = 1
      let pan = UIPanGestureRecognizer(target: controller, action: #selector(Coordinator.drag(_:)))
      pan.minimumNumberOfTouches = 2
      let zoom = UIPinchGestureRecognizer(
        target: controller, action: #selector(Coordinator.zoom(_:)))
      let focus = UITapGestureRecognizer(
        target: controller, action: #selector(Coordinator.focus(_:)))
      focus.numberOfTapsRequired = 2
      for gesture in [orbit, pan, zoom, focus] { view.addGestureRecognizer(gesture) }
      return view
    }
    func updateUIView(_ view: MTKView, context: Context) {
      context.coordinator.cutaway = cutaway
      view.setNeedsDisplay()
    }
    static func dismantleUIView(_ view: MTKView, coordinator: Coordinator) {
      view.delegate = nil
      coordinator.view = nil
    }

    @MainActor final class Coordinator: NSObject, @preconcurrency MTKViewDelegate {
      let scene: ViewerScene
      weak var view: MTKView?
      var queue: (any MTLCommandQueue)?
      var cutaway = false
      private var orbit = SplatOrbit()
      private var fitted = false
      private let onFailure: @MainActor () -> Void
      private let focal: Float = 1.9
      private var revision = 0
      private var draws = 0

      init(scene: ViewerScene, onFailure: @escaping @MainActor () -> Void) {
        self.onFailure = onFailure
        self.scene = scene
        super.init()
        orbit.center = scene.center
        orbit.pitch = 0.45
        orbit.yaw = 0.45
      }

      @objc func drag(_ gesture: UIPanGestureRecognizer) {
        guard let view else { return }
        let delta = gesture.translation(in: view)
        gesture.setTranslation(.zero, in: view)
        if gesture.minimumNumberOfTouches == 2 {
          orbit.pan(
            x: Float(delta.x), y: Float(delta.y), viewportHeight: Float(view.bounds.height),
            focal: focal)
        } else {
          orbit.drag(x: Float(delta.x), y: Float(delta.y))
        }
        revision += 1
        view.setNeedsDisplay()
      }
      @objc func zoom(_ gesture: UIPinchGestureRecognizer) {
        orbit.zoom(factor: Float(gesture.scale))
        gesture.scale = 1
        revision += 1
        view?.setNeedsDisplay()
      }
      private func pose() -> simd_float4x4 {
        let p = orbit.pose
        return simd_float4x4(
          columns: (
            SIMD4(p[0], p[4], p[8], 0), SIMD4(p[1], p[5], p[9], 0),
            SIMD4(p[2], p[6], p[10], 0), SIMD4(p[3], p[7], p[11], 1)
          ))
      }
      @objc func focus(_ gesture: UITapGestureRecognizer) {
        guard let view, view.bounds.height > 0 else { return }
        let point = gesture.location(in: view)
        let size = view.bounds.size
        let x = Float((point.x * 2 - size.width) / size.height) / focal
        let y = Float(1 - point.y * 2 / size.height) / focal
        let matrix = pose()
        let eye = SIMD3<Float>(matrix.columns.3.x, matrix.columns.3.y, matrix.columns.3.z)
        let d = matrix * SIMD4(x, y, -1, 0)
        let ray = simd_normalize(SIMD3(d.x, d.y, d.z))
        let cuts = scene.room.active(eye: eye, enabled: cutaway)
        revision += 1
        let token = revision
        Task { [weak self, scene] in
          let hit: SIMD3<Float>? = await Task.detached(priority: .userInitiated) {
            switch scene.content {
            case .mesh(_, _, let mesh): return mesh.hit(eye: eye, ray: ray, cuts: cuts)
            case .splat(_, let points): return points.hit(eye: eye, ray: ray, cuts: cuts)
            }
          }.value
          guard let self, revision == token, let hit else { return }
          orbit.center = hit
          orbit.distance = max(0.1, simd_distance(eye, hit) * 0.65)
          self.view?.setNeedsDisplay()
        }
      }

      func mtkView(_ view: MTKView, drawableSizeWillChange size: CGSize) { view.setNeedsDisplay() }

      func draw(in view: MTKView) {
        let size = view.drawableSize
        guard size.width > 0, size.height > 0 else { return }
        let aspect = Float(size.width / size.height)
        if !fitted {
          let scale = focal / min(1, aspect)
          orbit.distance = scene.radius * sqrt(1 + scale * scale)
          fitted = true
        }
        let camera = pose()
        let matrix = camera.inverse
        let eye = SIMD3<Float>(camera.columns.3.x, camera.columns.3.y, camera.columns.3.z)
        let cuts = scene.room.active(eye: eye, enabled: cutaway)
        let far = max(100, orbit.distance + scene.radius * 4)
        let depth = far / (0.02 - far)
        let projection = simd_float4x4(
          columns: (
            SIMD4(focal / aspect, 0, 0, 0), SIMD4(0, focal, 0, 0),
            SIMD4(0, 0, depth, -1), SIMD4(0, 0, 0.02 * depth, 0)
          ))
        if case .splat(let renderer, _) = scene.content {
          let accepted = renderer.update(view: matrix, projection: projection,
            size: SIMD2(Float(size.width), Float(size.height)), opacity: 1) { [weak self] seconds in
            Task { @MainActor [weak self] in
              guard let self, let view = self.view else { return }
              if seconds == nil { self.onFailure() } else { view.setNeedsDisplay() }
            }
          }
          if !accepted { view.setNeedsDisplay() }
          guard renderer.ready else { return }
        }
        guard let drawable = view.currentDrawable, let command = queue?.makeCommandBuffer() else {
          return
        }
        switch scene.content {
        case .mesh(let renderer, let buffers, _):
          renderer.render(
            to: drawable.texture, command: command, buffers: [buffers],
            projectionView: projection * matrix, cuts: cuts)
        case .splat(let renderer, _):
          renderer.render(to: drawable.texture, command: command, clear: true, cuts: cuts)
        }
        draws += 1
        let serial = draws
        command.addCompletedHandler { [weak self] _ in
          Task { @MainActor [weak self] in
            guard let self, draws == serial else { return }
            self.view?.accessibilityIdentifier = "viewer.canvas"
            self.view?.accessibilityValue = self.cutaway ? "Cutaway" : "Full"
          }
        }
        command.present(drawable)
        command.commit()
      }
    }
  }
#endif
