#if os(iOS)
  import LiveSplat
  @preconcurrency import GLTFKit2
  import SceneKit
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
          SceneView(scene: textured, options: [.allowsCameraControl, .autoenablesDefaultLighting])
            .ignoresSafeArea()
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
            .id(scene.id).ignoresSafeArea()
        }
        if loading && scene == nil { ProgressView() }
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
            if textured != nil {
              Image(systemName: "cube.fill").accessibilityLabel("Model")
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
        }
      }
      .foregroundStyle(.white)
      .accessibilityElement(children: .contain).accessibilityIdentifier("viewer.screen")
      .task(id: ViewerLoadKey(url: source?.download, retry: retry)) {
        loading = true
        failed = false
        defer { if !Task.isCancelled { loading = false } }
        let files = ScanSidecars(capture: capture.directory)
        let url = files.meshURL
        if scene == nil {
          let local = await Task.detached(priority: .userInitiated) {
            try? ViewerScene(meshURL: url)
          }.value
          guard !Task.isCancelled else { return }
          scene = local
        }
        guard let source else {
          failed = scene == nil
          return
        }
        do {
          if source.format == .model {
            let (file, response) = try await URLSession.shared.download(from: source.download)
            defer { try? FileManager.default.removeItem(at: file) }
            guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
            guard http.statusCode == 200 else { throw UploadError.http(http.statusCode, detail: nil) }
            // URLSession returns a temporary .tmp file. Preserve the GLB extension for the loader.
            let glb = file.appendingPathExtension("glb")
            try FileManager.default.moveItem(at: file, to: glb)
            defer { try? FileManager.default.removeItem(at: glb) }
            let asset = try await NativeMesh.load(glb)
            try Task.checkCancellation()
            textured = GLTFSCNSceneSource(asset: asset.value).defaultScene
            if textured == nil { throw LiveSplatError.unavailable }
            return
          }
          let cloud = try await ViewerScene.cloud(source, room: scene?.room, cache: files.splatCache)
          try Task.checkCancellation()
          scene = cloud
          if cloud.room.slabs.isEmpty { cutaway = false }
        } catch {
          guard !Task.isCancelled else { return }
          failed = true
          if source.format == .model {
            UploadDiagnostics.record(error, in: capture.uploadDirectory, captureID: capture.id, phase: .refine)
          }
        }
      }
    }
    private struct ViewerLoadKey: Equatable {
      let url: URL?
      let retry: Int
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
      let mesh = try ScanMesh(data: Data(contentsOf: meshURL, options: .mappedIfSafe))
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

    // Published PLY may be gigabytes. Download to disk and map only for ingestion.
    static func cloud(_ source: ViewerSource, room: RoomCutaway?, cache: URL) async throws -> ViewerScene {
      let metadata = try? await URLSession.shared.data(from: source.catalog)
      let frame = CloudSplatFrame(catalog: metadata?.0)
      try Task.checkCancellation()
      let (file, response) = try await URLSession.shared.download(from: source.download)
      defer { try? FileManager.default.removeItem(at: file) }
      guard (response as? HTTPURLResponse)?.statusCode == 200 else {
        throw LiveSplatError.unavailable
      }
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
