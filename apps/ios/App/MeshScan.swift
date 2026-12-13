#if os(iOS)
  @preconcurrency import ARKit
  @preconcurrency import Metal
  @preconcurrency import RealityKit
  import Foundation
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
    var ready: Bool { lock.withLock { renderState.ready } }
    var guidance: ScanGuidanceSample? { lock.withLock { summary } }
    func resize(_ size: CGSize) { lock.withLock { viewport = size } }

    // Worker only. Cycle through anchors instead of walking every vertex every frame.
    private var coverage = MeshCoverage()
    private var cache: [UUID: ScanMeshBuffers] = [:]
    private var latest: [ARMeshAnchor] = []
    private var cursor = 0
    private let device: any MTLDevice
    private static let anchorLimit = 512
    private static let vertexBudget = 16_384

    init?(size: CGSize) {
      guard let device = MTLCreateSystemDefaultDevice() else { return nil }
      self.device = device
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
      let snapshot = lock.withLock { renderState.snapshot() }
      guard let (renderer, buffers, matrix) = snapshot else {
        let blit = context.commandBuffer.makeBlitCommandEncoder()
        blit?.copy(from: context.sourceColorTexture, to: context.targetColorTexture)
        blit?.endEncoding()
        return
      }
      renderer.composite(
        context, buffers: buffers, projectionView: matrix, rule: MeshCoverageRule())
    }

    func stop() { lock.withLock { stopped = true } }
    func save(for directory: URL) async {
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        queue.async { [self] in
          defer { continuation.resume() }
          var combined = ScanMesh()
          for anchor in latest {
            guard let mesh = Self.geometry(anchor),
              combined.vertices.count + mesh.vertices.count <= 2_000_000,
              combined.faces.count + mesh.faces.count <= 4_000_000
            else { continue }
            combined.append(mesh)
          }
          // Sidecar failure must never invalidate or cancel a finalized recording.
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

      latest = frame.anchors.prefix(Self.anchorLimit).compactMap { $0 as? ARMeshAnchor }
      let ids = Set(latest.map(\.identifier))
      cache = cache.filter { ids.contains($0.key) }
      var remaining = Self.vertexBudget
      var sum = SIMD3<Float>.zero
      var seen = 0
      var incomplete = 0
      for _ in latest.indices {
        cursor %= latest.count
        let anchor = latest[cursor]
        let count = anchor.geometry.vertices.count
        if count > remaining && count <= Self.vertexBudget { break }
        cursor += 1
        guard count <= remaining, anchor.geometry.faces.count <= count * 4 else { continue }
        remaining -= count
        guard let mesh = Self.geometry(anchor) else { continue }
        let normals = anchor.geometry.normals
        var fade: [Float] = []
        fade.reserveCapacity(count)
        let pose = MeshPose(anchor.transform)
        for (i, p) in mesh.vertices.enumerated() {
          let normal = pose.rotate(Self.read(normals, i))
          let (hit, opacity) = observation.observe(
            point: p, normal: normal, coverage: &coverage, depth: depth)
          fade.append(opacity)
          if hit {
            sum += p
            seen += 1
            if opacity > 0 { incomplete += 1 }
          }
        }
        cache[anchor.identifier] = ScanMeshBuffers(mesh, opacity: fade, device: device)
      }
      // Limit GPU submissions independently of the archive size.
      var budget = 200_000
      var draw: [ScanMeshBuffers] = []
      for anchor in latest.sorted(by: {
        simd_distance_squared(camera, $0.transform.columns.3.xyz)
          < simd_distance_squared(camera, $1.transform.columns.3.xyz)
      }) {
        guard let buffer = cache[anchor.identifier] else { continue }
        budget -= anchor.geometry.vertices.count
        if budget < 0 { break }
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

    private static func read(_ source: ARGeometrySource, _ i: Int) -> SIMD3<Float> {
      let ptr = source.buffer.contents().advanced(by: source.offset + source.stride * i)
      return SIMD3(
        ptr.load(as: Float.self), ptr.load(fromByteOffset: 4, as: Float.self),
        ptr.load(fromByteOffset: 8, as: Float.self))
    }
    private static func geometry(_ anchor: ARMeshAnchor) -> ScanMesh? {
      let geometry = anchor.geometry
      let v = geometry.vertices
      let f = geometry.faces
      guard v.format == .float3, geometry.normals.format == .float3,
        geometry.normals.count == v.count, f.indexCountPerPrimitive == 3,
        f.bytesPerIndex == 4 || f.bytesPerIndex == 2
      else { return nil }
      let pose = MeshPose(anchor.transform)
      let vertices = (0..<v.count).map { pose.position(read(v, $0)) }
      let ptr = f.buffer.contents()
      func index(_ i: Int) -> UInt32 {
        f.bytesPerIndex == 4
          ? ptr.load(fromByteOffset: i * 4, as: UInt32.self)
          : UInt32(ptr.load(fromByteOffset: i * 2, as: UInt16.self))
      }
      let classes = geometry.classification
      var faces: [ScanMesh.Face] = []
      faces.reserveCapacity(f.count)
      for i in 0..<f.count {
        let indices = SIMD3(index(3 * i), index(3 * i + 1), index(3 * i + 2))
        guard indices.max() < UInt32(v.count) else { continue }
        var kind: UInt8 = 0
        if let classes, i < classes.count {
          kind = classes.buffer.contents().load(
            fromByteOffset: classes.offset + i * classes.stride,
            as: UInt8.self)
        }
        faces.append(.init(indices, classification: kind))
      }
      return ScanMesh(vertices: vertices, faces: faces)
    }
  }

  private extension MeshPose {
    init(_ transform: simd_float4x4) {
      let c = transform.columns
      self.init(x: c.0.xyz, y: c.1.xyz, z: c.2.xyz, origin: c.3.xyz)
    }
  }

  extension SIMD4 where Scalar == Float {
    fileprivate var xyz: SIMD3<Float> { SIMD3(x, y, z) }
  }
#endif
