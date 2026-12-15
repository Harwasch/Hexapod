#if os(iOS)
  @preconcurrency import ARKit
  @preconcurrency import Metal
  @preconcurrency import RealityKit
  import Foundation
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
    private var renderState = MeshRenderState<ScanMeshRenderer, ScanMeshBuffers, simd_float4x4>(
      matrix: matrix_identity_float4x4)
    private var summary: ScanGuidanceSample?
    private var stopped = false
    private var accepted = 0
    var stillCount: Int { lock.withLock { accepted } }
    var ready: Bool { lock.withLock { renderState.ready } }
    var guidance: ScanGuidanceSample? { lock.withLock { summary } }
    // Sample UIKit on the existing UI tick, never on the Metal callback.
    private var reduceMotion = true
    @MainActor func resize(_ size: CGSize) {
      let reduced = UIAccessibility.isReduceMotionEnabled
      lock.withLock {
        viewport = size
        reduceMotion = reduced
      }
    }

    // Worker only. Cycle through anchors instead of walking every vertex every frame.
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
      let size = lock.withLock { viewport }
      guard size.width > 0, size.height > 0 else { return }
      let vp =
        frame.camera.projectionMatrix(
          for: .portrait, viewportSize: size,
          zNear: 0.02, zFar: 100) * frame.camera.viewMatrix(for: .portrait)
      lock.withLock {
        renderState.matrix = vp
        guard !stopped else { return }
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
      let (snapshot, reduced) = lock.withLock { (renderState.snapshot(), reduceMotion) }
      // CameraActions installs this callback only after ready. The renderer is never removed.
      guard let (renderer, buffers, matrix) = snapshot else { return }
      renderer.composite(
        context, buffers: buffers, projectionView: matrix, rule: rule, reduceMotion: reduced)
    }

    func stop() {
      lock.withLock { stopped = true }
      motion.stopGyroUpdates()
    }
    func save(for directory: URL) async {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        queue.async { [self] in
          defer { continuation.resume() }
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
      let ids = Set(batches.map(\.id))
      cache = cache.filter { ids.contains($0.key) }
      var sum = SIMD3<Float>.zero
      var seen = 0
      var incomplete = 0
      var visible: [Surface] = []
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
            if session != nil, opacity > 0 {
              let facing = simd_dot(normal, camera - p) < 0 ? -normal : normal
              visible.append(Surface(point: p, normal: facing))
            }
            sum += p
            seen += 1
            if opacity > 0 { incomplete += 1 }
          }
        }
        cache[batch.id] = ScanMeshBuffers(
          mesh, opacity: fade, device: device, hints: hints,
          previous: cache[batch.id], time: frame.timestamp, rule: coverage.rule)
      }
      if session != nil { requestStill(input, visible) }
      // Limit GPU submissions independently of the archive size.
      var remaining = 200_000
      var draw: [ScanMeshBuffers] = []
      for batch in batches {
        guard var buffer = cache[batch.id], buffer.vertexCount <= remaining else { continue }
        buffer.refreshFade(from: coverage)
        cache[batch.id] = buffer
        remaining -= buffer.vertexCount
        draw.append(buffer)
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

    // Preview frames only nominate visible surfaces. Reproject against the actual
    // shutter pose and calibration before making any permanent contribution.
    private func requestStill(_ input: Input, _ visible: [Surface]) {
      let frame = input.frame
      guard let session, !pending, !lock.withLock({ stopped }),
        frame.timestamp - gate.last >= 1, let previous = input.previous,
        let gyro = gyroRate()
      else { return }
      let dt = frame.timestamp - previous.time
      guard dt > 0, dt < 0.15 else { return }
      let origin = input.camera.pose.origin
      // Close-ups can be inside the LiDAR near plane. Use a conservative 10 cm
      // motion estimate for a requested shutter if no reliable depth is available.
      guard let distance = CaptureCamera.centreDepth(frame) ?? (manual ? 0.1 : nil) else { return }
      let speed = Double(simd_distance(origin, previous.pose.origin)) / dt
      let k = frame.camera.intrinsics
      let scale = Float(4032 / frame.camera.imageResolution.width)
      guard
        let blur = StillGate.blur(
          gyro: gyro, speed: speed, distance: distance,
          focal: Double(max(k[0][0], k[1][1]) * scale), shutter: frame.camera.exposureDuration)
      else { return }
      let focal = min(k[0][0], k[1][1]) * scale
      var keys = Set<SIMD3<Int32>>()
      for hit in visible
      where coverage.still(
        point: hit.point, normal: hit.normal,
        camera: origin, time: frame.timestamp, focalPixels: focal, blurPixels: Float(blur),
        commit: false)
      {
        keys.insert(rule.key(hit.point))
        if keys.count >= gate.minimumCells { break }
      }
      let forced = manual
      guard gate.admit(time: frame.timestamp, manual: forced, cells: keys.count) else { return }
      pending = true
      manual = false
      let start = input.camera
      session.captureHighResolutionFrame { [weak self] still, error in
        guard let self else { return }
        let snapshot = still.map { ScanFrame($0) }
        self.queue.async { [self] in
          defer { pending = false }
          guard !lock.withLock({ stopped }), let still = snapshot?.frame,
            case .normal = still.camera.trackingState, let current = gyroRate(),
            CVPixelBufferGetWidth(still.capturedImage) >= 4000
          else { return }
          let pose = MeshPose(still.camera.transform)
          let elapsed = still.timestamp - start.time
          let velocity =
            elapsed > 0 ? Double(simd_distance(pose.origin, start.pose.origin)) / elapsed : speed
          let lens = still.camera.intrinsics
          guard
            let measured = StillGate.blur(
              gyro: max(gyro, current), speed: max(speed, velocity),
              distance: distance, focal: Double(max(lens[0][0], lens[1][1])),
              shutter: still.camera.exposureDuration)
          else { return }
          let f = min(lens[0][0], lens[1][1])
          var hits: [SIMD3<Int32>: Surface] = [:]
          for hit in visible {
            let p = pose.local(hit.point)
            guard p.z < 0 else { continue }
            let u = lens[2][0] - lens[0][0] * p.x / p.z
            let v = lens[2][1] + lens[1][1] * p.y / p.z
            guard u >= 0, v >= 0, u < Float(CVPixelBufferGetWidth(still.capturedImage)),
              v < Float(CVPixelBufferGetHeight(still.capturedImage)),
              coverage.still(
                point: hit.point, normal: hit.normal, camera: pose.origin,
                time: still.timestamp, focalPixels: f, blurPixels: Float(measured), commit: false)
            else { continue }
            hits[rule.key(hit.point)] = hit
          }
          guard forced || hits.count >= gate.minimumCells,
            ingress?.still(still, blur: measured) == true
          else { return }
          lock.withLock { accepted += 1 }
          for hit in hits.values {
            coverage.still(
              point: hit.point, normal: hit.normal, camera: pose.origin,
              time: still.timestamp, focalPixels: f, blurPixels: Float(measured), commit: true)
          }
        }
      }
    }

    private static func read(_ source: ARGeometrySource, _ i: Int) -> SIMD3<Float> {
      let ptr = source.buffer.contents().advanced(by: source.offset + source.stride * i)
      return SIMD3(
        ptr.load(as: Float.self), ptr.load(fromByteOffset: 4, as: Float.self),
        ptr.load(fromByteOffset: 8, as: Float.self))
    }
    private static func geometry(_ anchor: ARMeshAnchor, faces range: Range<Int>? = nil)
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
      func position(_ i: Int) -> SIMD3<Float> { pose.position(read(v, i)) }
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
