#if os(iOS)
  import LiveSplat
  @preconcurrency import MetalKit
  import SwiftUI
  import simd

  @MainActor struct ScanViewer: View {
    let capture: LocalCapture
    let source: ViewerSource?
    @Environment(\.dismiss) private var dismiss
    @State private var scene: ViewerScene?
    @State private var cutaway = false
    @State private var loading = true
    @State private var retry = 0
    @State private var failed = false

    var body: some View {
      ZStack {
        Color.black.ignoresSafeArea()
        if let scene {
          OrbitView(scene: scene, cutaway: cutaway)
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
            if let scene {
              Image(systemName: scene.isCloud ? "cloud.fill" : "cube")
                .accessibilityLabel(scene.isCloud ? "Cloud splat" : "LiDAR mesh")
            }
            Spacer()
            if loading && scene != nil { ProgressView() }
            if failed {
              Button {
                retry += 1
              } label: {
                Image(systemName: "arrow.clockwise")
              }
              .accessibilityLabel("Retry")
            }
            Button {
              cutaway.toggle()
            } label: {
              Image(systemName: cutaway ? "house.fill" : "house")
                .foregroundStyle(cutaway ? HexStyle.teal : .white)
            }
            .disabled(scene?.room.slabs.isEmpty != false)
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
      .task(id: ViewerLoadKey(url: source?.ply, retry: retry)) {
        loading = true
        failed = false
        defer { if !Task.isCancelled { loading = false } }
        let url = ScanSidecars(capture: capture.directory).meshURL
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
          let cloud = try await ViewerScene.cloud(source, room: scene?.room)
          try Task.checkCancellation()
          scene = cloud
          if cloud.room.slabs.isEmpty { cutaway = false }
        } catch { if !Task.isCancelled { failed = true } }
      }
    }
    private struct ViewerLoadKey: Equatable {
      let url: URL?
      let retry: Int
    }
  }

  /// Upload geometry once, retain only positions for splat sorting and picking.
  private final class ViewerScene: Sendable {
    enum Content: Sendable {
      case mesh(ScanMeshRenderer, MeshBuffers, ScanMesh)
      case splat(SavedSplatRenderer, SavedSplatSortData)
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
        let buffers = MeshBuffers(mesh, opacity: [], device: device)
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

    private init(splat: SavedSplat, alignedRoom: RoomCutaway?) throws {
      content = .splat(try SavedSplatRenderer(scene: splat), SavedSplatSortData(scene: splat))
      center = splat.center
      radius = splat.radius
      room = alignedRoom ?? RoomCutaway(mesh: ScanMesh())
    }

    // Published PLY may be gigabytes. Download to disk and map only for ingestion.
    static func cloud(_ source: ViewerSource, room: RoomCutaway?) async throws -> ViewerScene {
      let metadata = try? await URLSession.shared.data(from: source.catalog)
      let frame = CloudSplatFrame(catalog: metadata?.0)
      try Task.checkCancellation()
      let (file, response) = try await URLSession.shared.download(from: source.ply)
      defer { try? FileManager.default.removeItem(at: file) }
      guard (response as? HTTPURLResponse)?.statusCode == 200 else {
        throw LiveSplatError.unavailable
      }
      let data = try Data(contentsOf: file, options: .alwaysMapped)
      let splat = try SavedSplat(data: data, cloud: frame, displayLimit: 600_000)
      try Task.checkCancellation()
      return try ViewerScene(splat: splat, alignedRoom: frame.aligned ? room : nil)
    }
  }

  /// Draw on demand. Gestures update matrices immediately. Only one background
  /// depth sort can be outstanding, and neither pan nor clipping changes order.
  @MainActor private struct OrbitView: UIViewRepresentable {
    let scene: ViewerScene
    let cutaway: Bool
    func makeCoordinator() -> Coordinator { Coordinator(scene: scene) }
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
      private var sorting = false
      private var sorted: SIMD3<Float>?
      private var pending: (SIMD3<Float>, Data)?
      private let focal: Float = 1.9
      private var revision = 0
      private var draws = 0

      init(scene: ViewerScene) {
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
        if case .splat(let renderer, let points) = scene.content {
          if renderer.update(
            view: matrix, projection: projection,
            size: SIMD2(Float(size.width), Float(size.height)), opacity: 1, indices: pending?.1)
          {
            if let pending {
              sorted = pending.0
              self.pending = nil
            }
          } else {
            view.setNeedsDisplay()
          }
          if !sorting && pending == nil {
            var rows: [Float] = []
            for row in 0..<4 { for col in 0..<4 { rows.append(matrix[col][row]) } }
            if SplatSortPolicy.shouldSort(previous: sorted, viewRows: rows),
              let direction = SplatSortPolicy.direction(viewRows: rows)
            {
              sorting = true
              Task { [weak self, rows] in
                let data = await Task.detached(priority: .userInitiated) {
                  points.sortedIndices(viewRows: rows)
                }.value
                self?.pending = (direction, data)
                self?.sorting = false
                self?.view?.setNeedsDisplay()
              }
            }
          }
          guard sorted != nil else { return }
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
