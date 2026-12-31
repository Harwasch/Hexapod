#if canImport(LiveKit) && canImport(ARKit) && os(iOS)
  @preconcurrency import ARKit
  import Accelerate
  import Compression
  import CoreVideo
  import Foundation
  import LiveLink
  import Metal
  import simd

  /// Only the private pool can construct one. Immutable once handed to the consumer.
  struct PreviewImage: @unchecked Sendable {
    let pixels: CVPixelBuffer
    fileprivate init(_ pixels: CVPixelBuffer) { self.pixels = pixels }
  }

  struct RoomFrame: Sendable {
    let timestamp: Double
    let recording: Bool
    let transform: simd_float4x4
    let timing: PreviewTiming
    let image: PreviewImage?
    let depth: Packet?
    /// The same depth for the live surface, largest size first: the first that fits is sent.
    let fine: [FineDepth]
    let mesh: (coarse: Bool, packets: [Packet])?
  }

  /// The serial AR delegate owns the pool and mesh schedule. Only demand and
  /// alignment cross back from the single consumer, together under the lock.
  final class RoomPreview: ScanPreviewSink, @unchecked Sendable {
    private let lock = NSLock()
    private let uplink: ScanUplink
    private var poolWidth = 0

    init(uplink: ScanUplink) { self.uplink = uplink }

    private var admission = PreviewAdmission()
    private var meshHz: @Sendable () -> Int = { 10 }
    private var alignment = matrix_identity_float4x4
    private let pipe = AsyncStream<RoomFrame>.makeStream(bufferingPolicy: .bufferingOldest(1))
    private var pool: CVPixelBufferPool?
    private var nextFine = 0.0
    private var anchors = AnchorPreview()

    // Registration owns the main pipe. A parallel, lossy tap can show the
    // current scan while the HTTP match is in flight, without taking its frames.
    private var tap: AsyncStream<RoomFrame>.Continuation?
    private var nextTap = 0.0

    func startHolding() -> AsyncStream<RoomFrame> {
      let channel = AsyncStream<RoomFrame>.makeStream(bufferingPolicy: .bufferingNewest(1))
      lock.withLock {
        tap = channel.continuation
        nextTap = 0
      }
      return channel.stream
    }

    func stopHolding() {
      lock.withLock {
        tap?.finish()
        tap = nil
      }
    }

    func finish() {
      stopHolding()
      pipe.continuation.finish()
    }

    func next(_ demand: PreviewAdmission.Demand, alignment: simd_float4x4 = matrix_identity_float4x4,
      meshHz: @escaping @Sendable () -> Int = { 10 })
      async -> RoomFrame?
    {
      lock.withLock {
        self.alignment = alignment
        self.meshHz = meshHz
        admission.request(demand)
      }
      var iterator = pipe.stream.makeAsyncIterator()
      return await iterator.next()
    }

    func offer(_ frame: ARFrame, recording: Bool) {
      func canMatch() -> Bool {
        guard case .normal = frame.camera.trackingState else { return false }
        return frame.sceneDepth != nil
      }
      let limits = uplink.plan
      guard !limits.stopped else { return }
      let (plan, alignment, holding) = lock.withLock {
        let plan = admission.take(at: frame.timestamp, recording: recording,
          meshHz: meshHz(), canMatch: canMatch())
        let send = tap != nil && recording && frame.timestamp >= nextTap && canMatch()
        if send { nextTap = frame.timestamp + 1 / Double(limits.pairsHz) }
        return (plan, self.alignment, send ? tap : nil)
      }
      guard plan != nil || holding != nil else { return }
      let k = frame.camera.intrinsics
      let size = frame.camera.imageResolution
      let ms = nowMS()
      let timing = PreviewTiming(
        ms: ms, fx: k.columns.0.x, fy: k.columns.1.y, cx: k.columns.2.x, cy: k.columns.2.y,
        width: Float(size.width), height: Float(size.height))
      let wantsFine = plan?.depth == true && recording && limits.depth && frame.timestamp >= nextFine
      if wantsFine { nextFine = frame.timestamp + 1 / Double(FineDepth.hz) }
      let copy = RoomFrame(
        timestamp: frame.timestamp, recording: recording,
        transform: alignment * frame.camera.transform, timing: timing,
        image: holding != nil || plan?.video == true ? copyImage(frame.capturedImage, width: limits.width) : nil,
        depth: holding != nil || plan?.depth == true ? frame.sceneDepth.flatMap { depth($0.depthMap, ms: ms) } : nil,
        fine: wantsFine ? fine(frame) : [],
        mesh: plan?.mesh == true ? anchors.next(frame, alignment: alignment, scanning: recording) : nil)
      if plan != nil { pipe.continuation.yield(copy) }
      holding?.yield(copy)
    }

    // Scale both NV12 planes synchronously. No lazy CIImage or GPU command
    // can retain the camera source. WebRTC can retain at most three copies.
    private func copyImage(_ source: CVPixelBuffer, width: Int) -> PreviewImage? {
      let format = CVPixelBufferGetPixelFormatType(source)
      guard format == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
        || format == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange else { return nil }
      guard width > 0 else { return nil }
      if pool == nil || poolWidth != width {
        pool = nil
        poolWidth = width
        let height = width * CVPixelBufferGetHeight(source) / CVPixelBufferGetWidth(source)
        let attributes: [CFString: Any] = [
          kCVPixelBufferPixelFormatTypeKey: format,
          kCVPixelBufferWidthKey: width, kCVPixelBufferHeightKey: height / 2 * 2,
          kCVPixelBufferIOSurfacePropertiesKey: [:] as [String: Any],
        ]
        guard CVPixelBufferPoolCreate(nil, nil, attributes as CFDictionary, &pool) == kCVReturnSuccess
        else { return nil }
      }
      let limit = [kCVPixelBufferPoolAllocationThresholdKey: 3] as CFDictionary
      var buffer: CVPixelBuffer?
      guard let pool,
        CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(nil, pool, limit, &buffer) == kCVReturnSuccess,
        let buffer, CVPixelBufferGetPixelFormatType(buffer) == format,
        CVPixelBufferLockBaseAddress(source, .readOnly) == kCVReturnSuccess else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(source, .readOnly) }
      guard CVPixelBufferLockBaseAddress(buffer, []) == kCVReturnSuccess else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(buffer, []) }

      func plane(_ image: CVPixelBuffer, _ index: Int) -> vImage_Buffer? {
        guard let base = CVPixelBufferGetBaseAddressOfPlane(image, index) else { return nil }
        return vImage_Buffer(data: base, height: vImagePixelCount(CVPixelBufferGetHeightOfPlane(image, index)),
          width: vImagePixelCount(CVPixelBufferGetWidthOfPlane(image, index)),
          rowBytes: CVPixelBufferGetBytesPerRowOfPlane(image, index))
      }
      let flags = vImage_Flags(kvImageDoNotTile)
      guard var y = plane(source, 0), var uv = plane(source, 1),
        var outY = plane(buffer, 0), var outUV = plane(buffer, 1),
        vImageScale_Planar8(&y, &outY, nil, flags) == kvImageNoError,
        vImageScale_CbCr8(&uv, &outUV, nil, flags) == kvImageNoError else { return nil }
      return PreviewImage(buffer)
    }
    /// Nothing the LiDAR has low confidence in: that is what floated around in the live 3D.
    private func fine(_ frame: ARFrame) -> [FineDepth] {
      guard case .normal = frame.camera.trackingState,
        let scene = frame.sceneDepth, let trust = scene.confidenceMap else { return [] }
      let image = scene.depthMap
      let w = CVPixelBufferGetWidth(image), h = CVPixelBufferGetHeight(image)
      guard CVPixelBufferGetPixelFormatType(image) == kCVPixelFormatType_DepthFloat32,
        CVPixelBufferGetWidth(trust) == w, CVPixelBufferGetHeight(trust) == h,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else { return [] }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard CVPixelBufferLockBaseAddress(trust, .readOnly) == kCVReturnSuccess else { return [] }
      defer { CVPixelBufferUnlockBaseAddress(trust, .readOnly) }
      guard let depths = CVPixelBufferGetBaseAddress(image),
        let levels = CVPixelBufferGetBaseAddress(trust) else { return [] }
      let depthRow = CVPixelBufferGetBytesPerRow(image), levelRow = CVPixelBufferGetBytesPerRow(trust)
      let high = UInt8(ARConfidenceLevel.high.rawValue), medium = UInt8(ARConfidenceLevel.medium.rawValue)
      return FineDepth.sizes.map { size in
        var grid = [UInt16]()
        var sure = [Bool]()
        grid.reserveCapacity(size.w * size.h)
        sure.reserveCapacity(size.w * size.h)
        for y in 0..<size.h {
          let v = (2 * y + 1) * h / (2 * size.h)
          for x in 0..<size.w {
            let u = (2 * x + 1) * w / (2 * size.w)
            let z = depths.load(fromByteOffset: v * depthRow + u * 4, as: Float.self)
            let level = levels.load(fromByteOffset: v * levelRow + u, as: UInt8.self)
            grid.append(level >= medium && z > 0 && z < 65.535 ? UInt16(z * 1000) : 0)
            sure.append(level >= high)
          }
        }
        return FineDepth(width: size.w, height: size.h, depth: grid, sure: sure)
      }
    }

    private func depth(_ image: CVPixelBuffer, ms: UInt64) -> Packet? {
      guard CVPixelBufferGetPixelFormatType(image) == kCVPixelFormatType_DepthFloat32,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
      else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard let base = CVPixelBufferGetBaseAddress(image) else { return nil }
      let w = CVPixelBufferGetWidth(image)
      let h = CVPixelBufferGetHeight(image)
      let stride = CVPixelBufferGetBytesPerRow(image)
      var result = Packet(.depth, ms: ms)
      result.width = 80
      result.height = 60
      result.indices.reserveCapacity(80 * 60)
      for y in 0..<60 {
        let row = ((2 * y + 1) * h / 120) * stride
        for x in 0..<80 {
          let z = base.load(fromByteOffset: row + ((2 * x + 1) * w / 160) * 4, as: Float.self)
          result.indices.append(z > 0 && z < 65.535 ? UInt16(z * 1000) : 0)
        }
      }
      return result
    }
  }

  /// A raw deflate stream: Apple's "zlib" is one without its header.
  func deflated(_ data: Data) -> Data? {
    var out = Data(count: FineDepth.most)
    let size = out.withUnsafeMutableBytes { to in
      data.withUnsafeBytes { from -> Int in
        guard let target = to.bindMemory(to: UInt8.self).baseAddress,
          let source = from.bindMemory(to: UInt8.self).baseAddress else { return 0 }
        return compression_encode_buffer(target, to.count, source, from.count, nil, COMPRESSION_ZLIB)
      }
    }
    // 0: it did not fit.
    return size > 0 ? out.prefix(size) : nil
  }

  // Refresh one bounded section each tick, including unchanged geometry for late subscribers.
  private struct AnchorPreview {
    private var schedule = MeshSchedule()
    mutating func next(_ frame: ARFrame, alignment: simd_float4x4, scanning: Bool) -> (coarse: Bool, packets: [Packet])? {
      let anchors = frame.anchors.compactMap { $0 as? ARMeshAnchor }
      // ARKit hands out a new geometry object when an anchor's mesh changes (MeshScan relies
      // on the same identity). A moved anchor moves its world vertices too.
      let state = Dictionary(
        anchors.map { anchor -> (UUID, MeshSchedule.Anchor) in
          var hasher = Hasher()
          hasher.combine(ObjectIdentifier(anchor.geometry))
          hasher.combine(anchor.geometry.faces.count)
          let c = anchor.transform.columns
          for column in [c.0, c.1, c.2, c.3] {
            for axis in 0..<4 { hasher.combine(column[axis].bitPattern) }
          }
          return (anchor.identifier,
            MeshSchedule.Anchor(count: anchor.geometry.faces.count, version: hasher.finalize()))
        },
        uniquingKeysWith: { _, last in last })
      guard let send = schedule.send(anchors: state, scanning: scanning) else { return nil }
      if let key = send.remove {
        var packet = Packet(.remove, ms: nowMS())
        packet.anchor = key
        return (false, [packet])
      }
      let packets = send.batches.compactMap { batch -> Packet? in
        guard let anchor = anchors.first(where: { $0.identifier == batch.anchor }) else { return nil }
        return copy(batch, anchor, alignment)
      }
      return packets.isEmpty ? nil : (send.coarse, packets)
    }

    private func copy(_ batch: MeshSchedule.Batch, _ anchor: ARMeshAnchor,
      _ alignment: simd_float4x4) -> Packet?
    {
      let range = batch.faces
      let vertices = anchor.geometry.vertices
      let faces = anchor.geometry.faces
      guard vertices.format == .float3, faces.indexCountPerPrimitive == 3,
        [2, 4].contains(faces.bytesPerIndex)
      else { return nil }
      var packet = Packet(batch.kind, ms: nowMS())
      packet.anchor = batch.id
      packet.color = 0  // Uncoloured spatial geometry.
      var local = [Int: UInt16]()
      let indices = faces.buffer.contents()
      for i in (range.lowerBound * 3)..<(range.upperBound * 3) {
        let index =
          faces.bytesPerIndex == 4
          ? Int(indices.load(fromByteOffset: i * 4, as: UInt32.self))
          : Int(indices.load(fromByteOffset: i * 2, as: UInt16.self))
        guard index < vertices.count else { return nil }
        if let existing = local[index] {
          packet.indices.append(existing)
          continue
        }
        let point = vertices.buffer.contents().advanced(
          by: vertices.offset + index * vertices.stride)
        let f = point.assumingMemoryBound(to: Float.self)
        let v = alignment * anchor.transform * SIMD4<Float>(f[0], f[1], f[2], 1)
        let next = UInt16(packet.values.count / 3)
        local[index] = next
        packet.indices.append(next)
        packet.values += [v.x, v.y, v.z]
      }
      return packet
    }
  }
#endif
