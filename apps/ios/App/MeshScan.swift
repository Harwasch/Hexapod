#if os(iOS)
  @preconcurrency import ARKit
  @preconcurrency import Metal
  @preconcurrency import RealityKit
  import Foundation
  import CoreVideo
  @preconcurrency import CoreMotion
  import LiveSplat
  import UIKit
  import simd

  /// One per recording. The delegate only updates the camera and offers a frame.
  /// The serial worker owns all AR geometry reads, hashing and GPU buffer creation.
  final class MeshScan: @unchecked Sendable {
    private let queue = DispatchQueue(label: "hex.mesh", qos: .utility)
    private let lock = NSLock()
    private var previousCamera: MeshCameraSample?
    private var admission = MeshAdmission()
    private var viewport: CGSize
    private struct Draw {
      let anchor: UUID
      let buffer: ScanMeshBuffers
    }
    private var renderFrame: ARFrame?
    private var orientation = UIInterfaceOrientation.portrait
    private var cells: ScanCellBuffer?
    private var diagnostics = ModelDiagnostics()
    private var renderState = MeshRenderState<ScanMeshRenderer, Draw, simd_float4x4>(
      matrix: matrix_identity_float4x4)
    private var summary: ScanGuidanceSample?
    private var stopped = false
    private var accepted = 0
    var stillCount: Int { lock.withLock { accepted } }
    var ready: Bool { lock.withLock { renderState.ready } }
    var guidance: ScanGuidanceSample? { lock.withLock { summary } }
    // Sample UIKit on the existing UI tick, never on the Metal callback.
    private var reduceMotion = true
    @MainActor func resize(_ size: CGSize, orientation: UIInterfaceOrientation) {
      let reduced = UIAccessibility.isReduceMotionEnabled
      lock.withLock {
        viewport = size
        self.orientation = orientation
        reduceMotion = reduced
      }
    }

    // Worker only. Video observations rotate through a bounded slice.
    private var coverage = MeshCoverage()
    private var cache: [MeshBatch.ID: ScanMeshBuffers] = [:]
    private var latest: [ARMeshAnchor] = []
    private var budget = MeshBudget()
    private let device: any MTLDevice
    private static let anchorLimit = 512

    private let rule: MeshCoverageRule
    private let session: ARSession?
    private let ingress: ScanIngress?
    private let motion = CMMotionManager()
    private var gate = StillGate()
    private var pending = false
    private var manual = false
    private var lastNomination = -Double.infinity
    func shutter() { queue.async { [self] in manual = true } }

    init?(size: CGSize, session: ARSession? = nil, ingress: ScanIngress? = nil) {
      guard let device = MTLCreateSystemDefaultDevice() else { return nil }
      self.device = device
      self.session = session
      self.ingress = ingress
      rule = session == nil ? MeshCoverageRule() : .model()
      coverage = MeshCoverage(rule: rule)
      if session != nil {
        motion.gyroUpdateInterval = 1.0 / 100
        motion.startGyroUpdates()
      }
      viewport = size
      queue.async { [self] in
        let value = try? ScanMeshRenderer(device: device)
        lock.withLock { renderState.renderer = value }
      }
    }
    private struct Input: @unchecked Sendable {
      let frame: ARFrame
      let camera: MeshCameraSample
      let previous: MeshCameraSample?
    }
    func offer(_ frame: ARFrame) {
      let (size, orientation) = lock.withLock { (viewport, self.orientation) }
      guard size.width > 0, size.height > 0 else { return }
      let vp = session != nil ? matrix_identity_float4x4 :
        frame.camera.projectionMatrix(
          for: orientation, viewportSize: size,
          zNear: 0.02, zFar: 100) * frame.camera.viewMatrix(for: orientation)
      lock.withLock {
        guard !stopped else { return }
        renderState.matrix = vp
        if session != nil { renderFrame = frame }
        let camera = MeshCameraSample(pose: MeshPose(frame.camera.transform), time: frame.timestamp)
        let previous = previousCamera
        previousCamera = camera
        guard admission.admit(frame.timestamp) else { return }
        let input = Input(frame: frame, camera: camera, previous: previous)
        queue.async { [self] in
          autoreleasepool { process(input) }
          lock.withLock { admission.complete() }
        }
      }
    }

    func render(_ context: ARView.PostProcessContext) {
      let (snapshot, reduced, frame, orientation, cells) = lock.withLock {
        (renderState.snapshot(), reduceMotion, renderFrame, self.orientation, self.cells)
      }
      guard let (renderer, batches, matrix) = snapshot else { return }
      guard session != nil else {
        renderer.composite(context, buffers: batches.map(\.buffer), projectionView: matrix,
          rule: rule, reduceMotion: reduced)
        return
      }

      // RealityKit's source texture does not identify its ARFrame. Use one
      // retained frame for image, intrinsics, pose AND anchor corrections.
      let target = context.targetColorTexture
      let size = CGSize(width: target.width, height: target.height)
      guard let frame, let camera = cameraPlanes(frame, orientation: orientation, size: size,
        command: context.commandBuffer) else {
        renderer.composite(context, buffers: [], projectionView: matrix, rule: rule, reduceMotion: reduced)
        return
      }
      let vp = frame.camera.projectionMatrix(for: orientation, viewportSize: size,
        zNear: 0.02, zFar: 100) * frame.camera.viewMatrix(for: orientation)
      var transforms: [UUID: simd_float4x4] = [:]
      for case let anchor as ARMeshAnchor in frame.anchors {
        transforms[anchor.identifier] = anchor.transform
      }
      let buffers = batches.compactMap { batch -> ScanMeshBuffers? in
        guard let model = transforms[batch.anchor] else { return nil }
        var buffer = batch.buffer
        buffer.modelMatrix = model
        return buffer
      }
      renderer.composite(context, buffers: buffers, projectionView: vp, rule: rule,
        reduceMotion: reduced, planes: camera, cells: cells)
    }

    // Retain the Core Video wrappers until Metal has read both camera planes.
    private struct CameraLifetime: @unchecked Sendable {
      let image: CVPixelBuffer
      let y, uv: CVMetalTexture
    }
    private var textureCache: CVMetalTextureCache?
    private func cameraPlanes(_ frame: ARFrame, orientation: UIInterfaceOrientation,
      size: CGSize, command: any MTLCommandBuffer) -> ScanCameraPlanes?
    {
      if textureCache == nil {
        CVMetalTextureCacheCreate(nil, nil, device, nil, &textureCache)
      }
      let image = frame.capturedImage
      let format = CVPixelBufferGetPixelFormatType(image)
      guard let textureCache, CVPixelBufferGetPlaneCount(image) == 2,
        format == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange ||
        format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange else { return nil }
      func texture(_ plane: Int, _ format: MTLPixelFormat) -> CVMetalTexture? {
        var result: CVMetalTexture?
        CVMetalTextureCacheCreateTextureFromImage(nil, textureCache, image, nil, format,
          CVPixelBufferGetWidthOfPlane(image, plane), CVPixelBufferGetHeightOfPlane(image, plane),
          plane, &result)
        return result
      }
      guard let y = texture(0, .r8Unorm), let uv = texture(1, .rg8Unorm),
        let luma = CVMetalTextureGetTexture(y), let chroma = CVMetalTextureGetTexture(uv)
      else { return nil }
      let lifetime = CameraLifetime(image: image, y: y, uv: uv)
      command.addCompletedHandler { _ in withExtendedLifetime(lifetime) {} }
      let inverse = frame.displayTransform(for: orientation, viewportSize: size).inverted()
      let matrix = CVBufferCopyAttachment(image, kCVImageBufferYCbCrMatrixKey, nil) as? String
      return ScanCameraPlanes(luma: luma, chroma: chroma,
        x: SIMD3(Float(inverse.a), Float(inverse.c), Float(inverse.tx)),
        y: SIMD3(Float(inverse.b), Float(inverse.d), Float(inverse.ty)),
        videoRange: format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        rec709: matrix == (kCVImageBufferYCbCrMatrix_ITU_R_709_2 as String))
    }

    func stop() {
      lock.withLock { stopped = true }
      motion.stopGyroUpdates()
    }
    func save(for directory: URL) async {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        queue.async { [self] in
          defer { continuation.resume() }
          if session != nil { try? diagnostics.export(for: directory) }
          var combined = ScanMesh()
          for anchor in latest {
            guard let mesh = Self.geometry(anchor)?.mesh,
              combined.vertices.count + mesh.vertices.count <= 2_000_000,
              combined.faces.count + mesh.faces.count <= 4_000_000
            else { continue }
            combined.append(mesh)
          }
          if session != nil, !combined.faces.isEmpty {
            do {
              try combined.encoded().write(
                to: directory.appendingPathComponent("mesh.ply"), options: .atomic)
            } catch { NSLog("Could not retain scan mesh") }
          }
          do { try ScanSidecars(capture: directory).save(combined, coverage: coverage) } catch {
            NSLog("Local scan geometry could not be saved")
          }
        }
      }
    }

    private func process(_ input: Input) {
      let frame = input.frame
      guard case .normal = frame.camera.trackingState,
        let map = frame.sceneDepth?.depthMap,
        CVPixelBufferGetPixelFormatType(map) == kCVPixelFormatType_DepthFloat32,
        CVPixelBufferLockBaseAddress(map, .readOnly) == kCVReturnSuccess
      else { return }
      defer { CVPixelBufferUnlockBaseAddress(map, .readOnly) }
      guard let pixels = CVPixelBufferGetBaseAddress(map) else { return }
      let width = CVPixelBufferGetWidth(map)
      let height = CVPixelBufferGetHeight(map)
      let stride = CVPixelBufferGetBytesPerRow(map)
      let k = frame.camera.intrinsics
      let image = frame.camera.imageResolution
      let camera = input.camera.pose.origin
      let observation = MeshObservation(
        camera: input.camera, previous: input.previous,
        focal: SIMD2(k[0][0], k[1][1]), principal: SIMD2(k[2][0], k[2][1]),
        imageSize: SIMD2(Float(image.width), Float(image.height)),
        depthSize: SIMD2(Float(width), Float(height)), shutter: frame.camera.exposureDuration)
      func depth(_ x: Int, _ y: Int) -> Float {
        pixels.load(fromByteOffset: y * stride + x * MemoryLayout<Float>.stride, as: Float.self)
      }

      latest = Array(
        frame.anchors.compactMap { $0 as? ARMeshAnchor }.sorted {
          simd_distance_squared(camera, $0.transform.columns.3.xyz)
            < simd_distance_squared(camera, $1.transform.columns.3.xyz)
        }.prefix(Self.anchorLimit))
      let anchors = Dictionary(uniqueKeysWithValues: latest.map { ($0.identifier, $0) })
      let batches = latest.flatMap {
        MeshBatch.batches(
          anchor: $0.identifier, vertices: $0.geometry.vertices.count,
          faces: $0.geometry.faces.count)
      }
      if session != nil {
        processModel(input, observation: observation, batches: batches, anchors: anchors, depth: depth)
        return
      }
      let ids = Set(batches.map(\.id))
      cache = cache.filter { ids.contains($0.key) }
      var sum = SIMD3<Float>.zero
      var seen = 0
      var incomplete = 0
      for batch in budget.take(batches) {
        guard let anchor = anchors[batch.id.anchor],
          let (mesh, indices) = Self.geometry(anchor, faces: batch.faces)
        else { continue }
        let normals = anchor.geometry.normals
        var fade: [Float] = []
        var hints: [MeshHint] = []
        hints.reserveCapacity(mesh.vertices.count)
        fade.reserveCapacity(mesh.vertices.count)
        let pose = MeshPose(anchor.transform)
        for (i, p) in mesh.vertices.enumerated() {
          let normal = pose.rotate(Self.read(normals, indices?[i] ?? i))
          let (hit, opacity, hint) = observation.observe(
            point: p, normal: normal, coverage: &coverage, depth: depth)
          fade.append(opacity)
          hints.append(hint)
          if hit {
            sum += p
            seen += 1
            if opacity > 0 { incomplete += 1 }
          }
        }
        cache[batch.id] = ScanMeshBuffers(
          mesh, opacity: fade, device: device, hints: hints,
          previous: cache[batch.id], time: frame.timestamp, rule: coverage.rule)
      }
      // Limit GPU submissions independently of the archive size.
      var remaining = 200_000
      var draw: [Draw] = []
      for batch in batches {
        guard var buffer = cache[batch.id], buffer.vertexCount <= remaining else { continue }
        buffer.refreshFade(from: coverage)
        cache[batch.id] = buffer
        remaining -= buffer.vertexCount
        draw.append(Draw(anchor: batch.id.anchor, buffer: buffer))
      }
      lock.withLock {
        renderState.buffers = draw
        if seen > 0 {
          summary = ScanGuidanceSample(
            center: sum / Float(seen), camera: camera,
            observedCells: seen, shortSpreadFraction: Float(incomplete) / Float(seen),
            timestamp: frame.timestamp)
        }
      }
    }

    // Local geometry is independent of the current anchor transform. ARKit
    // can replace the geometry wrapper without changing the vertex/index data.
    private struct LocalBatch {
      let source: ARMeshGeometry
      let mesh: ScanMesh
      let indices: [Int]?
      let buffer: ScanMeshBuffers
    }
    private var local: [MeshBatch.ID: LocalBatch] = [:]

    private func processModel(_ input: Input, observation: MeshObservation,
      batches: [MeshBatch], anchors: [UUID: ARMeshAnchor], depth: (Int, Int) -> Float)
    {
      var remaining = 200_000
      var draw: [Draw] = []
      var visible: [Surface] = []
      let time = input.camera.time
      let nominate = !pending && ingress?.readyForStill == true && time - gate.last >= 1 &&
        (manual || time - lastNomination >= 0.25)
      if nominate { lastNomination = time }
      var live = Set<MeshBatch.ID>()
      for batch in batches {
        guard let anchor = anchors[batch.id.anchor], batch.vertexCost <= remaining else { continue }
        let source = anchor.geometry
        if local[batch.id]?.source !== source {
          guard let (mesh, indices) = Self.geometry(anchor, faces: batch.faces, local: true) else { continue }
          let old = local[batch.id]
          let buffer = old?.mesh == mesh ? old?.buffer : ScanMeshBuffers(local: mesh, device: device)
          guard let buffer else { continue }
          local[batch.id] = LocalBatch(source: source, mesh: mesh, indices: indices, buffer: buffer)
        }
        guard let entry = local[batch.id] else { continue }
        live.insert(batch.id)
        remaining -= entry.buffer.vertexCount
        draw.append(Draw(anchor: anchor.identifier, buffer: entry.buffer))
        guard nominate else { continue }

        // Nominate from the entire draw set at shutter cadence. A rolling
        // video slice cannot represent all surfaces visible to one exposure.
        let pose = MeshPose(anchor.transform)
        for (i, vertex) in entry.mesh.vertices.enumerated() {
          let p = pose.position(vertex)
          guard observation.visiblePixel(p, voxel: rule.voxel, depth: depth) != nil else { continue }
          let normal = pose.rotate(Self.read(source.normals, entry.indices?[i] ?? i))
          let facing = simd_dot(normal, input.camera.pose.origin - p) < 0 ? -normal : normal
          visible.append(Surface(point: p, normal: facing))
        }
      }
      local = local.filter { live.contains($0.key) }
      lock.withLock { renderState.buffers = draw }
      if nominate { requestStill(input, visible) }
    }

    private struct Surface: Sendable {
      let point, normal: SIMD3<Float>
    }

    private func gyroRate() -> Double? {
      guard let data = motion.gyroData,
        abs(ProcessInfo.processInfo.systemUptime - data.timestamp) < 0.15
      else { return nil }
      let w = data.rotationRate
      return sqrt(w.x * w.x + w.y * w.y + w.z * w.z)
    }

    private static func sharpness(_ image: CVPixelBuffer) -> Double? {
      let format = CVPixelBufferGetPixelFormatType(image)
      guard format == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange ||
        format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard let ptr = CVPixelBufferGetBaseAddressOfPlane(image, 0) else { return nil }
      let pitch = CVPixelBufferGetBytesPerRowOfPlane(image, 0)
      let height = CVPixelBufferGetHeightOfPlane(image, 0)
      let bytes = UnsafeBufferPointer(start: ptr.assumingMemoryBound(to: UInt8.self), count: height * pitch)
      return StillGate.edgeWidth(luma: bytes, width: CVPixelBufferGetWidthOfPlane(image, 0),
        height: height, pitch: pitch)
    }

    private func predictedBlur(_ input: Input, focal: Float) -> Double? {
      guard let previous = input.previous, input.camera.time > previous.time,
        let gyro = gyroRate(), let distance = CaptureCamera.centreDepth(input.frame) else { return nil }
      let delta = simd_distance(input.camera.pose.origin, previous.pose.origin)
      return StillGate.prediction(gyro: gyro, speed: Double(delta) / (input.camera.time - previous.time),
        distance: distance, focal: Double(focal), shutter: input.frame.camera.exposureDuration)
    }

    // Preview frames only nominate visible surfaces. Reproject against the actual
    // shutter pose and calibration before making any permanent contribution.
    private func requestStill(_ input: Input, _ visible: [Surface]) {
      let frame = input.frame
      guard let session, !pending, !lock.withLock({ stopped }) else { return }
      let origin = input.camera.pose.origin
      let k = frame.camera.intrinsics
      let scale = Float(4032 / frame.camera.imageResolution.width)
      let focal = min(k[0][0], k[1][1]) * scale
      var keys = Set<SIMD3<Int32>>()
      for hit in visible
      where coverage.still(
        point: hit.point, normal: hit.normal,
        camera: origin, time: frame.timestamp, focalPixels: focal, blurPixels: 0, commit: false)
      {
        keys.insert(rule.key(hit.point))
        if keys.count >= gate.minimumCells { break }
      }
      let forced = manual
      guard gate.admit(time: frame.timestamp, manual: forced, cells: keys.count) else { return }
      pending = true
      manual = false
      let prediction = predictedBlur(input, focal: focal)
      session.captureHighResolutionFrame { [weak self] still, error in
        guard let self else { return }
        let code = (error as NSError?)?.code
        let snapshot = still.map { ScanFrame($0) }
        self.queue.async { [self] in
          defer { pending = false }
          guard !lock.withLock({ stopped }) else { return }
          let measured = snapshot.flatMap { Self.sharpness($0.frame.capturedImage) }
          let outcome = accept(snapshot?.frame, measured: measured, visible: visible, forced: forced)
          diagnostics.record(outcome)
          NSLog("Model still %@ predictedPx=%.2f edgePx=%.2f error=%ld", outcome.rawValue,
            prediction ?? -1, measured ?? -1, code ?? 0)
        }
      }
    }

    private func accept(_ still: ARFrame?, measured: Double?, visible: [Surface],
      forced: Bool) -> ModelDiagnostics.Outcome
    {
      guard let still else { return .captureError }
      guard case .normal = still.camera.trackingState else { return .tracking }
      let width = CVPixelBufferGetWidth(still.capturedImage)
      let height = CVPixelBufferGetHeight(still.capturedImage)
      guard width >= 4000 else { return .resolution }
      guard still.camera.exposureDuration > 0 else { return .exposure }
      guard let measured else { return .texture }
      guard Float(measured) < rule.blurLimitPixels else { return .blur }
      let pose = MeshPose(still.camera.transform)
      let lens = still.camera.intrinsics
      let f = min(lens[0][0], lens[1][1])
      var hits: [SIMD3<Int32>: Surface] = [:]
      for hit in visible {
        let p = pose.local(hit.point)
        guard p.z < 0 else { continue }
        let u = lens[2][0] - lens[0][0] * p.x / p.z
        let v = lens[2][1] + lens[1][1] * p.y / p.z
        guard u >= 0, v >= 0, u < Float(width), v < Float(height),
          coverage.still(point: hit.point, normal: hit.normal, camera: pose.origin,
            time: still.timestamp, focalPixels: f, blurPixels: Float(measured), commit: false)
        else { continue }
        hits[rule.key(hit.point)] = hit
      }
      guard forced || hits.count >= gate.minimumCells else { return .novelty }
      guard ingress?.still(still, blur: measured) == true else { return .writer }
      for hit in hits.values {
        coverage.still(point: hit.point, normal: hit.normal, camera: pose.origin,
          time: still.timestamp, focalPixels: f, blurPixels: Float(measured), commit: true)
      }
      // Publish with the count, without waiting for another admitted mesh pass.
      let next = hits.isEmpty ? nil : ScanCellBuffer(coverage, device: device)
      lock.withLock {
        if let next { cells = next }
        accepted += 1
      }
      return .accepted
    }

    private static func read(_ source: ARGeometrySource, _ i: Int) -> SIMD3<Float> {
      let ptr = source.buffer.contents().advanced(by: source.offset + source.stride * i)
      return SIMD3(
        ptr.load(as: Float.self), ptr.load(fromByteOffset: 4, as: Float.self),
        ptr.load(fromByteOffset: 8, as: Float.self))
    }
    private static func geometry(_ anchor: ARMeshAnchor, faces range: Range<Int>? = nil, local: Bool = false)
      -> (mesh: ScanMesh, indices: [Int]?)?
    {
      let geometry = anchor.geometry
      let v = geometry.vertices
      let f = geometry.faces
      guard v.format == .float3, geometry.normals.format == .float3,
        geometry.normals.count == v.count, f.indexCountPerPrimitive == 3,
        f.bytesPerIndex == 4 || f.bytesPerIndex == 2
      else { return nil }
      let pose = MeshPose(anchor.transform)
      func position(_ i: Int) -> SIMD3<Float> { local ? read(v, i) : pose.position(read(v, i)) }
      let ptr = f.buffer.contents()
      func index(_ i: Int) -> UInt32 {
        f.bytesPerIndex == 4
          ? ptr.load(fromByteOffset: i * 4, as: UInt32.self)
          : UInt32(ptr.load(fromByteOffset: i * 2, as: UInt16.self))
      }
      let classes = geometry.classification
      func face(_ i: Int) -> ScanMesh.Face? {
        let indices = SIMD3(index(3 * i), index(3 * i + 1), index(3 * i + 2))
        guard indices.max() < UInt32(v.count) else { return nil }
        var kind: UInt8 = 0
        if let classes, i < classes.count {
          kind = classes.buffer.contents().load(
            fromByteOffset: classes.offset + i * classes.stride,
            as: UInt8.self)
        }
        return .init(indices, classification: kind)
      }
      if let range {
        let batch = MeshBatch.compact(range, face: face)
        return (ScanMesh(vertices: batch.indices.map(position), faces: batch.faces), batch.indices)
      }
      return (
        ScanMesh(vertices: (0..<v.count).map(position), faces: (0..<f.count).compactMap(face)), nil
      )
    }
  }

  extension MeshPose {
    fileprivate init(_ transform: simd_float4x4) {
      let c = transform.columns
      self.init(x: c.0.xyz, y: c.1.xyz, z: c.2.xyz, origin: c.3.xyz)
    }
  }

  extension SIMD4 where Scalar == Float {
    fileprivate var xyz: SIMD3<Float> { SIMD3(x, y, z) }
  }
#endif
