#if os(iOS)
  @preconcurrency import ARKit
  @preconcurrency import Metal
  @preconcurrency import RealityKit
  import Foundation
  import CoreVideo
  @preconcurrency import CoreMotion
  import LiveSplat
  import Capture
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
    private var renderFrame: ARFrame?
    private var orientation = UIInterfaceOrientation.portrait
    private var cells: ScanCellBuffer?
    private var diagnostics = ModelDiagnostics()
    private var renderer: ScanMeshRenderer?
    private var stopped = false
    private var accepted = 0
    private var fraction = 0.0
    var credit: Double { lock.withLock { fraction } }
    var stillCount: Int { lock.withLock { accepted } }
    var ready: Bool { lock.withLock { renderer != nil && renderFrame != nil } }
    var cleared: ScanCellBuffer? { lock.withLock { cells } }

    @MainActor func resize(_ size: CGSize, orientation: UIInterfaceOrientation) {
      lock.withLock {
        viewport = size
        self.orientation = orientation
      }
    }

    // Worker only. The overlay and the shutter have independent lifetimes.
    private var coverage = ScanCoverage()
    private var publishedCount = 0
    private var survey = ModelSurvey()
    private var latest: [ARMeshAnchor] = []
    private var perf = ScanPerfMeter()
    private var sampledVertices = 0
    private let device: any MTLDevice
    private static let anchorLimit = 512

    private let session: ARSession?
    private let ingress: ScanIngress
    private let worker: ScanRecordingWorker
    private var journal: SessionJournal { worker.journal }
    private let motion = CMMotionManager()
    private var writing = false
    private var waiting: CheckedContinuation<Void, Never>?
    private var manual = false
    private var lastNomination = -Double.infinity
    func shutter() { queue.async { [self] in manual = true } }

    init?(size: CGSize, session: ARSession? = nil, ingress: ScanIngress, worker: ScanRecordingWorker) {
      guard let device = MTLCreateSystemDefaultDevice() else { return nil }
      self.device = device
      self.session = session
      self.ingress = ingress
      self.worker = worker
      if session != nil, motion.isGyroAvailable {
        motion.gyroUpdateInterval = 1.0 / 100
        motion.startGyroUpdates()
      }
      viewport = size
      queue.async { [self] in
        let value = try? ScanMeshRenderer(device: device)
        lock.withLock { renderer = value }
      }
    }
    private struct Input: @unchecked Sendable {
      let frame: ARFrame
      let camera: MeshCameraSample
      let previous: MeshCameraSample?
    }
    func offer(_ frame: ARFrame) {
      lock.withLock {
        guard !stopped, viewport.width > 0, viewport.height > 0 else { return }
        renderFrame = frame
        let camera = MeshCameraSample(pose: MeshPose(frame.camera.transform), time: frame.timestamp)
        let previous = previousCamera
        guard case .normal = frame.camera.trackingState else {
          previousCamera = nil
          return
        }
        previousCamera = camera
        guard admission.admit(frame.timestamp) else { return }
        let input = Input(frame: frame, camera: camera, previous: previous)
        queue.async { [self] in
          let began = ProcessInfo.processInfo.systemUptime
          autoreleasepool { process(input) }
          let spent = ProcessInfo.processInfo.systemUptime - began
          if let sample = perf.record(time: input.camera.time, seconds: spent) {
            journal.record(.perf(time: sample.time, fps: sample.fps, ms: sample.ms,
              anchors: latest.count, vertices: sampledVertices))
          }
          lock.withLock { admission.complete() }
        }
      }
    }

    func render(_ context: ARView.PostProcessContext) {
      let (renderer, frame, orientation, cells) = lock.withLock {
        (self.renderer, renderFrame, self.orientation, self.cells)
      }
      guard let renderer, let frame else { return }
      context.commandBuffer.addCompletedHandler { [self] _ in withExtendedLifetime(self) {} }
      let target = context.targetColorTexture
      let size = CGSize(width: target.width, height: target.height)
      let camera = cameraPlanes(frame, orientation: orientation, size: size, command: context.commandBuffer)
      let k = frame.camera.intrinsics
      let w = Float(frame.camera.imageResolution.width), h = Float(frame.camera.imageResolution.height)
      var depth: (any MTLTexture)?
      if let cache = textureCache, let map = frame.sceneDepth?.depthMap {
        var wrapper: CVMetalTexture?
        CVMetalTextureCacheCreateTextureFromImage(nil, cache, map, nil, .r32Float,
          CVPixelBufferGetWidth(map), CVPixelBufferGetHeight(map), 0, &wrapper)
        if let wrapper {
          depth = CVMetalTextureGetTexture(wrapper)
          let lifetime = DepthLifetime(map: map, texture: wrapper)
          context.commandBuffer.addCompletedHandler { _ in withExtendedLifetime(lifetime) {} }
        }
      }
      renderer.composite(context, planes: camera, depth: depth, world: frame.camera.transform,
        intrinsics: SIMD4(k[0][0] / w, k[1][1] / h, k[2][0] / w, k[2][1] / h),
        cells: cells, time: frame.timestamp)
    }

    private struct DepthLifetime: @unchecked Sendable {
      let map: CVPixelBuffer
      let texture: CVMetalTexture
    }

    // Retain the Core Video wrappers until Metal has read both camera planes.
    private struct CameraLifetime: @unchecked Sendable {
      let image: CVPixelBuffer
      let y, uv: CVMetalTexture
    }
    private var textureCache: CVMetalTextureCache?
    private func cameraPlanes(_ frame: ARFrame, orientation: UIInterfaceOrientation,
      size: CGSize, command: any MTLCommandBuffer) -> ScanCameraPlanes
    {
      if textureCache == nil {
        CVMetalTextureCacheCreate(nil, nil, device, nil, &textureCache)
      }
      let image = frame.capturedImage
      let inverse = frame.displayTransform(for: orientation, viewportSize: size).inverted()
      let x = SIMD3(Float(inverse.a), Float(inverse.c), Float(inverse.tx))
      let y = SIMD3(Float(inverse.b), Float(inverse.d), Float(inverse.ty))
      let format = CVPixelBufferGetPixelFormatType(image)
      guard let textureCache, CVPixelBufferGetPlaneCount(image) == 2,
        format == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange ||
        format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange else { return ScanCameraPlanes(x: x, y: y) }
      func texture(_ plane: Int, _ format: MTLPixelFormat) -> CVMetalTexture? {
        var result: CVMetalTexture?
        CVMetalTextureCacheCreateTextureFromImage(nil, textureCache, image, nil, format,
          CVPixelBufferGetWidthOfPlane(image, plane), CVPixelBufferGetHeightOfPlane(image, plane),
          plane, &result)
        return result
      }
      guard let lumaPlane = texture(0, .r8Unorm), let uv = texture(1, .rg8Unorm),
        let luma = CVMetalTextureGetTexture(lumaPlane), let chroma = CVMetalTextureGetTexture(uv)
      else { return ScanCameraPlanes(x: x, y: y) }
      let lifetime = CameraLifetime(image: image, y: lumaPlane, uv: uv)
      command.addCompletedHandler { _ in withExtendedLifetime(lifetime) {} }
      let matrix = CVBufferCopyAttachment(image, kCVImageBufferYCbCrMatrixKey, nil) as? String
      return ScanCameraPlanes(luma: luma, chroma: chroma,
        x: x, y: y,
        videoRange: format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        rec709: matrix == (kCVImageBufferYCbCrMatrix_ITU_R_709_2 as String))
    }

    func stop() {
      lock.withLock {
        stopped = true
        renderFrame = nil
      }
      motion.stopGyroUpdates()
    }
    func drainShutter() async {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        queue.async { [self] in
          journal.record(.finish)
          survey.finish()
          if survey.canSeal { continuation.resume(); return }
          waiting = continuation
          // A paused ARSession may never deliver its callback. A disk
          // write already in progress must always drain, even after timeout.
          queue.asyncAfter(deadline: .now() + 5) { [weak self] in
            guard let self, self.waiting != nil, !self.writing else { return }
            self.journal.record(.error(stage: "shutter", code: "timeout"))
            self.resolve(nil, code: nil)
          }
        }
      }
    }

    func save(for directory: URL) async -> ModelDiagnostics {
      await withCheckedContinuation { continuation in
        queue.async { [self] in
          defer { continuation.resume(returning: diagnostics) }
          // The shutter and mesh queue have drained. Free GPU buffers before flattening.
          local.removeAll()
          snapshots.removeAll()
          lock.withLock {
            renderer = nil
            cells = nil
          }
          var combined = ScanMesh()
          for anchor in latest {
            guard anchor.geometry.vertices.count <= 2_000_000 - combined.vertices.count,
              anchor.geometry.faces.count <= 4_000_000 - combined.faces.count,
              let mesh = Self.geometry(anchor)?.mesh
            else { continue }
            combined.append(mesh)
          }
          latest.removeAll()
          do {
            let files = ScanSidecars(capture: directory)
            if session == nil {
              try files.save(combined, coverage: coverage)
            } else {
              try files.save(combined, coverage: survey.coverage,
                original: directory.appendingPathComponent("mesh.ply"))
            }
          } catch {
            journal.record(.error(stage: "sidecar", code: ModelDiagnostics.reason(error)))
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

      if let mask = frame.sceneDepth?.confidenceMap,
        CVPixelBufferGetPixelFormatType(mask) == kCVPixelFormatType_OneComponent8,
        CVPixelBufferGetWidth(mask) == width, CVPixelBufferGetHeight(mask) == height,
        CVPixelBufferLockBaseAddress(mask, .readOnly) == kCVReturnSuccess
      {
        defer { CVPixelBufferUnlockBaseAddress(mask, .readOnly) }
        if let bytes = CVPixelBufferGetBaseAddress(mask) {
          let pitch = CVPixelBufferGetBytesPerRow(mask)
          observation.accumulate(into: &coverage, depth: depth) { x, y in
            bytes.load(fromByteOffset: y * pitch + x, as: UInt8.self)
          }
          if coverage.clearedCount != publishedCount,
            let next = ScanCellBuffer(coverage, device: device)
          {
            publishedCount = coverage.clearedCount
            lock.withLock { cells = next }
          }
          lock.withLock { fraction = coverage.fraction }
        }
      }

      latest = Array(
        frame.anchors.compactMap { $0 as? ARMeshAnchor }.sorted {
          simd_distance_squared(camera, $0.transform.columns.3.xyz)
            < simd_distance_squared(camera, $1.transform.columns.3.xyz)
        }.prefix(Self.anchorLimit))
      // Keep the evidence frame stable during the asynchronous JPEG write.
      guard !writing else { return }
      let anchors = Dictionary(latest.map { ($0.identifier, $0) }, uniquingKeysWith: { _, next in next })
      let changed = anchors.mapValues { MeshPose($0.transform) }.filter { survey.poses[$0.key] != $0.value }
      let removed = survey.poses.keys.filter { anchors[$0] == nil }
      if !changed.isEmpty || !removed.isEmpty {
        journal.record(.anchors(time: frame.timestamp, changed: changed, removed: removed))
        survey.update(changed, removed: removed)
      }
      snapshotGeometry(time: frame.timestamp, anchors: anchors)
      guard session != nil, !survey.pending, ingress.readyForStill,
        frame.timestamp - survey.gate.last >= 1,
        manual || frame.timestamp - lastNomination >= 0.25 else { return }
      lastNomination = frame.timestamp
      let batches = latest.flatMap {
        MeshBatch.batches(
          anchor: $0.identifier, vertices: $0.geometry.vertices.count,
          faces: $0.geometry.faces.count)
      }
      processModel(input, observation: observation, batches: batches, anchors: anchors, depth: depth)
    }

    private var lastSnapshot = -Double.infinity
    private var snapshots: [UUID: ARMeshGeometry] = [:]
    private func snapshotGeometry(time: Double, anchors: [UUID: ARMeshAnchor]) {
      guard time - lastSnapshot >= 1, journal.canSnapshot else { return }
      lastSnapshot = time
      snapshots = snapshots.filter { anchors[$0.key] != nil }
      for anchor in latest where snapshots[anchor.identifier] !== anchor.geometry {
        guard journal.canSnapshot else { break }
        guard let mesh = Self.geometry(anchor, local: true)?.mesh, !mesh.faces.isEmpty else { continue }
        journal.snapshot(time: time, anchor: anchor.identifier, mesh: mesh)
        snapshots[anchor.identifier] = anchor.geometry
      }
    }

    // Local geometry is independent of the current anchor transform. ARKit
    // can replace the geometry wrapper without changing the vertex/index data.
    private struct LocalBatch {
      let source: ARMeshGeometry
      let mesh: ScanMesh
      let indices: [Int]?
    }
    private var local: [MeshBatch.ID: LocalBatch] = [:]

    private func processModel(_ input: Input, observation: MeshObservation,
      batches: [MeshBatch], anchors: [UUID: ARMeshAnchor], depth: (Int, Int) -> Float)
    {
      var remaining = 200_000
      var visible: [ScanSurface] = []
      var live = Set<MeshBatch.ID>()
      for batch in batches {
        guard let anchor = anchors[batch.id.anchor], batch.vertexCost <= remaining else { continue }
        let source = anchor.geometry
        if local[batch.id]?.source !== source {
          guard let (mesh, indices) = Self.geometry(anchor, faces: batch.faces, local: true) else { continue }
          local[batch.id] = LocalBatch(source: source, mesh: mesh, indices: indices)
        }
        guard let entry = local[batch.id] else { continue }
        live.insert(batch.id)
        remaining -= entry.mesh.vertices.count
        let pose = MeshPose(anchor.transform)
        for (i, vertex) in entry.mesh.vertices.enumerated() {
          let p = pose.position(vertex)
          guard observation.visiblePixel(p, voxel: survey.coverage.rule.voxel, depth: depth) != nil else { continue }
          let normal = Self.read(source.normals, entry.indices?[i] ?? i)
          let back = simd_dot(pose.rotate(normal), input.camera.pose.origin - p) < 0
          visible.append(ScanSurface(anchor: anchor.identifier, point: vertex,
            normal: back ? -normal : normal))
        }
      }
      local = local.filter { live.contains($0.key) }
      sampledVertices = 200_000 - remaining
      requestStill(input, visible)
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
      let tenBit = format == kCVPixelFormatType_420YpCbCr10BiPlanarFullRange ||
        format == kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
      guard tenBit || format == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange ||
        format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard let ptr = CVPixelBufferGetBaseAddressOfPlane(image, 0) else { return nil }
      let pitch = CVPixelBufferGetBytesPerRowOfPlane(image, 0)
      let height = CVPixelBufferGetHeightOfPlane(image, 0)
      let bytes = UnsafeBufferPointer(start: ptr.assumingMemoryBound(to: UInt8.self), count: height * pitch)
      return StillGate.edgeWidth(luma: bytes, width: CVPixelBufferGetWidthOfPlane(image, 0),
        height: height, pitch: pitch, pixelStride: tenBit ? 2 : 1)
    }

    private func requestStill(_ input: Input, _ visible: [ScanSurface]) {
      guard let session, !lock.withLock({ stopped }) else { return }
      let frame = input.frame
      let origin = input.camera.pose.origin
      let k = frame.camera.intrinsics
      let scale = Float(4032 / frame.camera.imageResolution.width)
      var speed: Double?
      if let previous = input.previous, input.camera.time > previous.time {
        speed = Double(simd_distance(origin, previous.pose.origin)) / (input.camera.time - previous.time)
      }
      let request = StillRequest(time: frame.timestamp, manual: manual, origin: origin,
        focal: min(k[0][0], k[1][1]) * scale, gyro: gyroRate(), speed: speed,
        distance: CaptureCamera.centreDepth(frame), shutter: frame.camera.exposureDuration)
      guard let count = survey.nominate(request, surfaces: visible) else {
        journal.record(.skipped(time: frame.timestamp, reason: "novelty"))
        return
      }
      manual = false
      session.captureHighResolutionFrame { [weak self] frame, error in
        guard let self else { return }
        let code = (error as NSError?)?.code
        let sample = frame.map { ScanSample($0, exposure: self.ingress.camera.exposure($0, still: true), still: true) }
        self.queue.async { [self] in resolve(sample, code: code) }
      }
      journal.request(request, cells: count, surfaces: visible)
    }

    private func resolve(_ sample: ScanSample?, code: Int?) {
      guard survey.pending, !writing else { return }
      let edge = sample.flatMap { Self.sharpness($0.image) }
      let frame = sample.map {
        CaptureFrame(index: stillCount, timestamp: $0.timestamp,
          transform: $0.transform, intrinsics: $0.intrinsics,
          imageWidth: CVPixelBufferGetWidth($0.image), imageHeight: CVPixelBufferGetHeight($0.image),
          trackingState: $0.tracking, exposure: $0.exposure)
      }
      let decision = survey.evaluate(frame, edge: edge)
      guard let sample else {
        complete(decision, frame: frame, edge: edge, written: false, code: code)
        return
      }
      writing = true
      let format = CVPixelBufferGetPixelFormatType(sample.image)
      Task { [self] in
        do {
          try await worker.store(sample, acceptedBlur: decision.outcome == .accepted ? edge : nil)
          queue.async { [self] in complete(decision, frame: frame, edge: edge, written: true, code: code, format: format) }
        } catch {
          journal.record(.error(stage: "shutterWrite", code: ModelDiagnostics.reason(error)))
          let number = (error as NSError).code
          queue.async { [self] in complete(decision, frame: frame, edge: edge, written: false, code: number, format: format) }
        }
      }
    }

    private func complete(_ decision: ModelSurvey.Decision, frame: CaptureFrame?,
      edge: Double?, written: Bool, code: Int?, format: UInt32? = nil)
    {
      var result = survey.complete(decision, frame: frame, edge: edge, written: written, errorCode: code)
      result.pixelFormat = format
      writing = false
      diagnostics.record(result.outcome)
      journal.record(.result(result))
      if result.outcome == .accepted {
        lock.withLock { accepted += 1 }
      }
      if survey.canSeal {
        waiting?.resume()
        waiting = nil
      }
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
