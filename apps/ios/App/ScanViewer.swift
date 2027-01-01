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

  extension TexturedWalls {
    static func apply(_ faces: Faces, to material: SCNMaterial) {
      material.cullMode = .back
      material.isDoubleSided = faces == .doubleSided
    }
  }

  /// Keep the actual format with the decoded scene. A failed GLB download
  /// can fall back to a phone USDZ while the selected layer is still Cloud.
  @MainActor struct TexturedModel {
    let scene: SCNScene
    let walls: TexturedWalls
    let place: PlaceModels?

    init(_ scene: SCNScene, kind: TexturedWalls.Kind, place: PlaceModels? = nil) {
      self.place = place
      self.scene = scene
      var determinants = [Float]()
      if kind == .cloudGLB {
        var nodes = [scene.rootNode]
        while let node = nodes.popLast() {
          if node.geometry != nil { determinants.append(node.simdWorldTransform.determinant) }
          nodes.append(contentsOf: node.childNodes)
        }
      }
      walls = TexturedWalls(kind: kind, determinants: determinants)
    }
  }

  @MainActor struct HistoricalMesh: View {
    let feed: PlaceFeed
    let version: Int
    let controls: PlaceViewer
    @State private var mesh: TexturedModel?

    var body: some View {
      Group {
        if let mesh {
          TexturedView(scene: mesh.scene, controls: controls,
            faces: mesh.walls.faces(cutaway: controls.cutaway)).id(controls.focus)
        } else if controls.failed {
          Image(systemName: "cube").accessibilityLabel("Model unavailable")
        } else { ProgressView() }
      }.task(id: controls.retry) {
        controls.loading = true
        controls.failed = false
        defer { if !Task.isCancelled { controls.loading = false } }
        do {
          let scene = try await NativeMesh.download(feed: feed, version: version)
          mesh = scene.map { TexturedModel($0, kind: .cloudGLB) }
          controls.canCut = mesh?.walls.canCut == true
          controls.failed = mesh == nil
          controls.rendered = mesh != nil
        } catch { if !Task.isCancelled { controls.failed = true } }
      }
    }
  }

  struct NativeMesh: @unchecked Sendable {
    @MainActor static func download(feed: PlaceFeed, version: Int) async throws -> SCNScene? {
      let (file, response) = try await URLSession.shared.download(
        for: feed.mesh(version: version), delegate: PhoneReads.Redirects())
      defer { try? FileManager.default.removeItem(at: file) }
      try Task.checkCancellation()
      guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
      let asset = try await NativeMesh.load(file)
      try Task.checkCancellation()
      return GLTFSCNSceneSource(asset: asset.value).defaultScene
    }

    let value: GLTFAsset
    static func load(_ url: URL) async throws -> Self {
      try await load { GLTFAsset.load(with: url, options: [:], handler: $0) }
    }

    static func load(_ data: Data) async throws -> Self {
      try await load { GLTFAsset.load(with: data, options: [:], handler: $0) }
    }

    private static func load(_ start: (@escaping GLTFAssetLoadingHandler) -> Void) async throws -> Self {
      try await withCheckedThrowingContinuation { continuation in
        start { _, status, asset, error, _ in
          if status == .complete, let asset {
            continuation.resume(returning: NativeMesh(value: asset))
          } else if status == .error || status == .complete {
            if let error { continuation.resume(throwing: error) }
            else { continuation.resume(throwing: LiveSplatError.unavailable) }
          }
        }
      }
    }
  }

  @MainActor struct ScanViewer: View {
    let capture: LocalCapture
    let source: ViewerSource?
    var embedded = false
    var placeViewer: PlaceViewer? = nil
    /// The whole place, textured. It opens first; the layers of this one scan stay in Expert.
    var place: PlaceModels? = nil
    @State private var localViewer = PlaceViewer(cutaway: false)
    private var controls: PlaceViewer { placeViewer ?? localViewer }
    @State private var fallback: UIImage?
    private typealias Layer = PlaceViewer.Layer
    private var files: ScanSidecars { ScanSidecars(capture: capture.directory) }
    private var phone: Bool { ModelQueue.shared.jobs[capture.id]?.phase == .ready }
    private var available: [Layer] {
      var layers: [Layer] = []
      if FileManager.default.fileExists(atPath: files.meshURL.path) { layers.append(.mesh) }
      if phone { layers.append(.phone) }
      if placeViewer != nil && !LaunchMode.current.isUITest && capture.phoneSplat != nil { layers.append(.splat) }
      if source != nil { layers.append(.cloud) }
      if place?.parts.isEmpty == false { layers.append(.place) }
      return layers
    }
    private var layer: Layer { controls.layer(available: available) }
    private var cloudFile: URL? { source?.cached(in: files) }
    private var shareURL: URL? {
      if layer == .phone { return files.model }
      if layer == .cloud, !controls.failed, let cloudFile, FileManager.default.fileExists(atPath: cloudFile.path) { return cloudFile }
      return nil
    }
    @Environment(\.dismiss) private var dismiss
    @State private var textured: TexturedModel?
    @State private var scene: ViewerScene?
    var body: some View {
      ZStack {
        HexStyle.bg.ignoresSafeArea()
        if let textured {
          let detail = BlockDetail(layer == .place ? place : nil, loaded: textured.place, testing: LaunchMode.current.isUITest)
          let visit = textured.place == nil ? nil : controls.blockSession
          TexturedView(scene: textured.scene, controls: placeViewer,
            faces: placeViewer.map { textured.walls.faces(cutaway: $0.cutaway) },
            detail: detail, placeFocus: detail == nil && visit == nil ? nil : controls.focus)
            .id(visit?.focus ?? controls.focus).ignoresSafeArea()
        } else if let scene {
          OrbitView(scene: scene, controls: placeViewer, cutaway: controls.cutaway && !scene.room.slabs.isEmpty,
            markers: controls.markers, polygon: controls.picking == .measure && controls.measurement.mode == .area) {
            guard self.scene?.id == scene.id else { return }
            controls.failed = true
            let url = ScanSidecars(capture: capture.directory).meshURL
            Task {
              let fallback = await Task.detached { try? ViewerScene(meshURL: url) }.value
              if self.scene?.id == scene.id { self.scene = fallback }
            }
          }
            .id("\(scene.id)-\(controls.focus)").ignoresSafeArea()
        } else if let fallback {
          Image(uiImage: fallback).resizable().scaledToFit()
        }
        if controls.loading && scene == nil && textured == nil { ProgressView() }
        if !controls.loading && scene == nil && textured == nil && fallback == nil {
          Image(systemName: "cube").foregroundStyle(HexStyle.mute).accessibilityLabel("Model unavailable")
        }
        if !embedded && placeViewer == nil {
        VStack {
          HStack {
            Button {
              dismiss()
            } label: {
              Image(systemName: "xmark")
            }
            .accessibilityLabel("Close").accessibilityIdentifier("viewer.close")
            Spacer()
            if capture.isSimulated { Text("Simulated").font(.instrument(.caption, strong: true)) }
            if let shareURL {
              ShareLink(item: shareURL) { Image(systemName: "square.and.arrow.up") }
                .accessibilityLabel("Share model")
            } else if let scene {
              Image(systemName: scene.isCloud ? "cloud.fill" : "cube")
                .accessibilityLabel(scene.isCloud ? "Cloud splat" : "LiDAR mesh")
            }
            Spacer()
            if controls.loading && scene != nil { ProgressView() }
            if controls.failed {
              Button {
                controls.retry += 1
              } label: {
                Image(systemName: "arrow.clockwise")
              }
              .accessibilityLabel("Retry")
            }
            Button {
              controls.cutaway.toggle()
            } label: {
              Text("Cutaway").font(.instrument(.body))
                .foregroundStyle(controls.cutaway ? HexStyle.ink : HexStyle.mute)
            }
            .disabled(textured != nil || scene?.room.slabs.isEmpty != false)
            .accessibilityLabel("Cutaway").accessibilityValue(controls.cutaway ? "On" : "Off")
            .accessibilityIdentifier("viewer.cutaway")
          }
          .buttonStyle(.bordered).buttonBorderShape(.capsule).controlSize(.large)
          .padding()
          Spacer()
          HStack(spacing: 16) {
            if FileManager.default.fileExists(atPath: files.meshURL.path) {
              select(.mesh, "Mesh")
            }
            if phone { select(.phone, "Phone") }
            if source != nil { select(.cloud, "Photo") }
            Button { controls.centre() } label: { Text("Recenter").font(.instrument(.body)).padding(.horizontal, 10).frame(minHeight: 44) }
          }.padding(10).background(.regularMaterial, in: Capsule()).padding()
        }
        }
      }
      .foregroundStyle(HexStyle.ink)
      .accessibilityElement(children: .contain).accessibilityIdentifier("viewer.screen")
      .onChange(of: capture.id, initial: true) { _, id in placeViewer?.bind(capture: id) }
      .onChange(of: textured != nil || scene != nil, initial: true) { _, visible in
        placeViewer?.rendered = visible
      }
      .onChange(of: available, initial: true) { _, layers in placeViewer?.choices = layers }
      .onChange(of: shareURL, initial: true) { _, url in placeViewer?.shareURL = url }
      .onChange(of: textured?.walls.canCut ?? (scene?.room.slabs.isEmpty == false), initial: true) { _, value in
        placeViewer?.canCut = value
      }
      .task(id: ViewerLoadKey(url: cloudFile, layer: layer, retry: controls.retry,
        parts: layer == .place ? place?.parts : nil)) {
        controls.loading = true
        controls.failed = false
        defer { if !Task.isCancelled { controls.loading = false } }
        // A newer build replaces the model on screen only once it is ready.
        if layer != .place { textured = nil }
        let needsMesh = layer.needsMesh(cloudFormat: source?.format)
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
        if layer == .place, let place, let card = await PlaceModelStore.shared.picture(place.feed.scene) {
          fallback = UIImage(data: card)
        } else if scene == nil && !capture.quarantined {
          fallback = await CapturePreview.image(directory: capture.directory)
        }
        guard !Task.isCancelled else { return }
        do {
          if layer == .place, let place {
            let parts = try await PlaceModelStore.shared.files(place.feed, place.parts)
            let model = try await PlaceModelScene.load(parts)
            try Task.checkCancellation()
            textured = TexturedModel(model.scene, kind: .cloudGLB, place: place)
            return
          }
          if layer == .phone {
            let model = files.model
            let loaded = try await Task.detached { try SceneAsset(url: model) }.value
            try Task.checkCancellation()
            textured = TexturedModel(loaded.scene, kind: .phoneUSDZ)
            return
          }
          if layer == .splat, let result = capture.phoneSplat, !LaunchMode.current.isUITest {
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
            controls.failed = scene == nil && !available.isEmpty
            return
          }
          if source.format == .model {
            let glb = try await source.asset(in: files, refresh: controls.retry > 0)
            let asset = try await NativeMesh.load(glb)
            try Task.checkCancellation()
            guard let model = GLTFSCNSceneSource(asset: asset.value).defaultScene
            else { throw LiveSplatError.unavailable }
            textured = TexturedModel(model, kind: .cloudGLB)
            try? source.rememberModel(in: files)
            return
          }
          let cloud = try await ViewerScene.cloud(source, room: scene?.room, files: files, refresh: controls.retry > 0)
          try Task.checkCancellation()
          scene = cloud
        } catch {
          guard !Task.isCancelled else { return }
          controls.failed = true
          if layer == .place, textured == nil {
            let local = await Task.detached(priority: .userInitiated) { try? ViewerScene(meshURL: url) }.value
            if !Task.isCancelled { scene = local }
          }
          if layer == .cloud, source?.format == .model {
            UploadDiagnostics.record(error, in: capture.uploadDirectory, captureID: capture.id, phase: .refine)
            if phone {
              let local = await Task.detached { try? SceneAsset(url: files.model) }.value
              if !Task.isCancelled, let local { textured = TexturedModel(local.scene, kind: .phoneUSDZ) }
            }
          }
        }
      }
    }
    private func select(_ value: Layer, _ title: String) -> some View {
      Button { controls.select(value) } label: {
        Text(title).font(.instrument(.body)).padding(.horizontal, 10).frame(minHeight: 44)
          .foregroundStyle(layer == value ? HexStyle.ink : HexStyle.mute)
      }.accessibilityAddTraits(layer == value ? .isSelected : [])
    }
    private struct ViewerLoadKey: Equatable {
      let url: URL?
      let layer: Layer
      let retry: Int
      let parts: [PlaceModelPart]?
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
  @MainActor struct TexturedView: UIViewRepresentable {
    let scene: SCNScene
    let controls: PlaceViewer?
    // After Stop and standalone viewers keep the imported material settings.
    var faces: TexturedWalls.Faces? = nil
    var initialOrbit: SplatOrbit? = nil
    var preserveOrbit = false
    var detail: BlockDetail?
    var placeFocus: Int?
    func makeCoordinator() -> Controller { Controller() }
    func makeUIView(context: Context) -> TexturedSceneView {
      let view = TexturedSceneView(frame: .zero)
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
    func updateUIView(_ view: TexturedSceneView, context: Context) {
      context.coordinator.controls = controls
      context.coordinator.configure(view, scene: scene, faces: faces,
        initialOrbit: initialOrbit, preserveOrbit: preserveOrbit, detail: detail, placeFocus: placeFocus)
    }
    static func dismantleUIView(_ view: TexturedSceneView, coordinator: Controller) {
      coordinator.stopBlocks()
      view.scene = nil
    }

    @MainActor final class Controller: NSObject {
      let node = SCNNode()
      weak var view: SCNView?
      weak var controls: PlaceViewer?
      private var orbit = SplatOrbit()
      private var appliedFaces: TexturedWalls.Faces?
      private var focusID: Int?
      private var opening = SplatOrbit()
      private var blocks: PlaceBlockScene?
      private var session: BlockSession?

      func stopBlocks() {
        if let blocks { session?.closing = blocks.close() }
        blocks = nil
      }

      func configure(_ view: TexturedSceneView, scene: SCNScene, faces: TexturedWalls.Faces?,
        initialOrbit: SplatOrbit?, preserveOrbit: Bool, detail: BlockDetail?, placeFocus: Int?) {
        self.view = view
        if view.scene !== scene || detail == nil { stopBlocks() }
        if let faces, view.scene !== scene || appliedFaces != faces {
          var nodes = [scene.rootNode]
          while let node = nodes.popLast() {
            nodes.append(contentsOf: node.childNodes)
            guard let geometry = node.geometry else { continue }
            if geometry.materials.isEmpty { geometry.materials = [SCNMaterial()] }
            for material in geometry.materials {
              TexturedWalls.apply(faces, to: material)
            }
          }
          appliedFaces = faces
          view.accessibilityValue = faces == .cullBack ? "Cutaway" : "Full"
        }
        if view.scene !== scene {
          let previous = preserveOrbit && view.scene != nil ? orbit : initialOrbit
          node.removeFromParentNode()
          view.scene = scene
          if let previous {
            orbit = previous
          } else {
            if placeFocus != nil { orbit = SplatOrbit() }
            let sphere = scene.rootNode.boundingSphere
            orbit.center = SIMD3(sphere.center.x, sphere.center.y, sphere.center.z)
            orbit.distance = max(0.1, sphere.radius * 3)
            orbit.pitch = 0.32
            opening = orbit
            controls?.axis?.apply(to: &orbit)
          }
          let camera = SCNCamera()
          camera.fieldOfView = 55
          camera.automaticallyAdjustsZRange = true
          node.camera = camera
          scene.rootNode.addChildNode(node)
          view.pointOfView = node
          apply()
        } else if let placeFocus, let focusID, focusID != placeFocus {
          // Recenter without rebuilding the view or measuring the detailed scene.
          orbit = opening
          controls?.axis?.apply(to: &orbit)
          apply()
        }
        focusID = placeFocus
        if let detail, let placeFocus {
          if blocks == nil {
            let visit = session ?? BlockSession(focus: placeFocus, available: Int(os_proc_available_memory()))
            session = visit
            controls?.blockSession = visit
            blocks = PlaceBlockScene(view: view, detail: detail, session: visit)
          }
          blocks?.configure(detail, faces: faces ?? .doubleSided)
        }
      }
      func apply() {
        let p = orbit.pose
        node.simdTransform = simd_float4x4(columns: (
          SIMD4(p[0],p[4],p[8],0), SIMD4(p[1],p[5],p[9],0),
          SIMD4(p[2],p[6],p[10],0), SIMD4(p[3],p[7],p[11],1)))
        blocks?.moved()
      }
      @objc func drag(_ gesture: UIPanGestureRecognizer) {
        guard let view else { return }
        controls?.didMove()
        let delta = gesture.translation(in: view)
        gesture.setTranslation(.zero, in: view)
        if gesture.numberOfTouches > 1 {
          orbit.pan(x: Float(delta.x), y: Float(delta.y), viewportHeight: Float(view.bounds.height), focal: 1.9)
        } else { orbit.drag(x: Float(delta.x), y: Float(delta.y)) }
        apply()
      }
      @objc func zoom(_ gesture: UIPinchGestureRecognizer) {
        controls?.didMove()
        orbit.zoom(factor: Float(gesture.scale))
        gesture.scale = 1
        apply()
      }
      @objc func focus(_ gesture: UITapGestureRecognizer) {
        let options: [SCNHitTestOption: Any]? = blocks == nil ? nil : [.ignoreHiddenNodes: true]
        guard let view, let hit = view.hitTest(gesture.location(in: view), options: options).first else { return }
        controls?.didMove()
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
        let buffers = ScanMeshBuffers(mesh, device: device)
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
      let metadata = try? await URLSession.shared.data(for: PhoneReads.request(source.catalog))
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
    let controls: PlaceViewer?
    let cutaway: Bool
    let markers: [SIMD3<Float>]
    let polygon: Bool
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
      controller.cutaway = cutaway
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
      controller.prepare(view, axis: controls?.axis)
      if case .mesh = scene.content, controls != nil {
        let pick = UITapGestureRecognizer(target: controller, action: #selector(Coordinator.pick(_:)))
        pick.require(toFail: focus)
        view.addGestureRecognizer(pick)
      }
      return view
    }
    func updateUIView(_ view: MTKView, context: Context) {
      context.coordinator.controls = controls
      context.coordinator.cutaway = cutaway
      context.coordinator.markers = markers
      context.coordinator.polygon = polygon
      view.setNeedsDisplay()
    }
    static func dismantleUIView(_ view: MTKView, coordinator: Coordinator) {
      view.delegate = nil
      coordinator.view = nil
    }

    @MainActor final class Coordinator: NSObject, @preconcurrency MTKViewDelegate {
      let scene: ViewerScene
      weak var view: MTKView?
      weak var controls: PlaceViewer?
      var queue: (any MTLCommandQueue)?
      var cutaway = false
      private var orbit = SplatOrbit()
      private var fit = PlaceFit()
      private let onFailure: @MainActor () -> Void
      private let focal: Float = 1.9
      private var revision = 0
      private var draws = 0
      private let stroke = CAShapeLayer()
      private let dots = CAShapeLayer()
      var markers: [SIMD3<Float>] = []
      var polygon = false

      func prepare(_ view: MTKView, axis: ViewAxis?) {
        axis?.apply(to: &orbit)
        guard case .mesh = scene.content else { return }
        stroke.fillColor = nil
        stroke.strokeColor = UIColor(HexStyle.ink).cgColor
        stroke.lineWidth = 1.5
        dots.fillColor = UIColor(HexStyle.ink).cgColor
        dots.strokeColor = UIColor(HexStyle.bg).cgColor
        dots.lineWidth = 1.5
        view.layer.addSublayer(stroke)
        view.layer.addSublayer(dots)
      }

      private func annotate(_ view: MTKView, matrix: simd_float4x4) {
        guard !markers.isEmpty || dots.path != nil else { return }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        guard !markers.isEmpty else { dots.path = nil; stroke.path = nil; return }
        let points = CGMutablePath(), line = CGMutablePath()
        var connected = false
        var complete = true
        for point in markers {
          let p = matrix * SIMD4(point, 1)
          guard p.w > 0.02 else { connected = false; complete = false; continue }
          let xy = CGPoint(x: view.bounds.midX * CGFloat(1 + p.x / p.w),
            y: view.bounds.midY * CGFloat(1 - p.y / p.w))
          if connected { line.addLine(to: xy) } else { line.move(to: xy) }
          connected = true
          points.addEllipse(in: CGRect(x: xy.x - 4, y: xy.y - 4, width: 8, height: 8))
        }
        if polygon && complete && markers.count >= 3 { line.closeSubpath() }
        stroke.path = line
        dots.path = points
      }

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
        controls?.didMove()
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
        controls?.didMove()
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
      @objc func pick(_ gesture: UITapGestureRecognizer) {
        guard let tool = controls?.picking, case .mesh = scene.content else { return }
        hit(gesture, tool: tool)
      }

      @objc func focus(_ gesture: UITapGestureRecognizer) {
        hit(gesture, tool: nil)
      }

      private func hit(_ gesture: UITapGestureRecognizer, tool: PlaceViewer.Pick?) {
        guard let view, view.bounds.height > 0 else { return }
        let measure = controls?.measurement
        let walls = cutaway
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
          if let tool {
            guard controls?.picking == tool, controls?.measurement == measure,
              self.cutaway == walls else { return }
            controls?.picked(hit)
            self.view?.setNeedsDisplay()
            return
          }
          controls?.didMove()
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
        orbit.distance = fit.update(distance: orbit.distance, aspect: aspect, radius: scene.radius, focal: focal)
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
        annotate(view, matrix: projection * matrix)
        draws += 1
        let serial = draws
        let cut = cutaway
        command.addCompletedHandler { [weak self] _ in
          Task { @MainActor [weak self] in
            guard let self, draws == serial else { return }
            self.view?.accessibilityIdentifier = "viewer.canvas"
            self.view?.accessibilityValue = cut ? "Cutaway" : "Full"
          }
        }
        command.present(drawable)
        command.commit()
      }
    }
  }
#endif
