#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal
  import OSLog
  #if canImport(RealityKit) && os(iOS)
    @preconcurrency import RealityKit
  #endif
  import simd

  func bindRoomCuts(_ cuts: [RoomSlab], encoder: any MTLRenderCommandEncoder, vertex: Bool) {
    // Always bind a valid address even for an inactive cutaway.
    func bind(_ ptr: UnsafeRawPointer, _ length: Int) {
      if vertex {
        encoder.setVertexBytes(ptr, length: length, index: 3)
      } else {
        encoder.setFragmentBytes(ptr, length: length, index: 1)
      }
    }
    if cuts.isEmpty {
      var empty = (SIMD4<Float>.zero, SIMD4<Float>.zero, SIMD4<Float>.zero, SIMD4<Float>.zero)
      withUnsafeBytes(of: &empty) { bind($0.baseAddress!, $0.count) }
    } else {
      cuts.withUnsafeBytes { bind($0.baseAddress!, $0.count) }
    }
  }

  public struct ScanCameraPlanes {
    fileprivate let luma, chroma: any MTLTexture
    fileprivate let x, y: SIMD4<Float>

    public init(luma: any MTLTexture, chroma: any MTLTexture, x: SIMD3<Float>, y: SIMD3<Float>,
      videoRange: Bool, rec709: Bool)
    {
      self.luma = luma
      self.chroma = chroma
      self.x = SIMD4(x, videoRange ? 2 : 1)
      self.y = SIMD4(y, rec709 ? 1 : 0)
    }
  }

  /// Publish a fresh immutable table on the mesh worker. In-flight commands
  /// retain the preceding allocation until they finish reading it.
  public struct ScanCellBuffer: @unchecked Sendable {
    fileprivate let buffer: any MTLBuffer
    fileprivate let grid: SIMD2<UInt32>

    fileprivate let published: Double?

    public init?(_ coverage: MeshCoverage, device: any MTLDevice,
      creditedAt: Double? = nil, published: Double? = nil) {
      self.published = published
      let table = MeshCellTable(coverage, creditedAt: creditedAt)
      grid = SIMD2(UInt32(table.slots.count - 1), (1 / coverage.rule.voxel).bitPattern)
      guard let buffer = table.slots.withUnsafeBytes({
        device.makeBuffer(bytes: $0.baseAddress!, length: $0.count, options: .storageModeShared)
      }) else { return nil }
      self.buffer = buffer
    }
  }

  /// Immutable buffers. Metal retains submitted resources until command completion.
  public struct ScanMeshBuffers: @unchecked Sendable {
    public let vertexCount: Int
    public var modelMatrix = matrix_identity_float4x4
    public var coverageMatrix: simd_float4x4?
    private let hintTime: Double
    private var scanVertices: UnsafeBufferPointer<ScanVertex> {
      UnsafeBufferPointer(start: vertices.contents().assumingMemoryBound(to: ScanVertex.self),
        count: vertexCount)
    }
    // Count on upload on the mesh worker, never walk the mesh on the render callback.
    private(set) var fadedCount: Int
    private var fadeRevision = -1
    fileprivate private(set) var vertices: any MTLBuffer
    fileprivate let indices: any MTLBuffer
    fileprivate let classes: (any MTLBuffer)?
    public mutating func refreshFade(from coverage: MeshCoverage, world: (SIMD3<Float>) -> SIMD3<Float> = { $0 }) {
      guard classes == nil, fadeRevision != coverage.fadeRevision else { return }
      if let updated = coverage.refreshedVertices(scanVertices, world: world) {
        let replacement = updated.withUnsafeBytes {
          vertices.device.makeBuffer(bytes: $0.baseAddress!, length: $0.count, options: .storageModeShared)
        }
        guard let replacement else { return }
        vertices = replacement
        fadedCount = updated.count { $0.fade < 1 }
      }
      fadeRevision = coverage.fadeRevision
    }

    public init?(local mesh: ScanMesh, device: any MTLDevice) {
      self.init(mesh, opacity: Array(repeating: 1, count: mesh.vertices.count), device: device)
    }

    public init?(_ mesh: ScanMesh, opacity: [Float], device: any MTLDevice,
      hints: [MeshHint] = [], previous: Self? = nil, time: Double = 0,
      rule: MeshCoverageRule = .init())
    {
      guard !mesh.faces.isEmpty, !mesh.vertices.isEmpty else { return nil }
      vertexCount = mesh.vertices.count
      hintTime = time
      var triangles: [UInt32] = []
      triangles.reserveCapacity(mesh.faces.count * 3)
      for face in mesh.faces {
        triangles.append(face.indices.x)
        triangles.append(face.indices.y)
        triangles.append(face.indices.z)
      }
      func upload<T>(_ array: [T]) -> (any MTLBuffer)? {
        array.withUnsafeBytes {
          device.makeBuffer(bytes: $0.baseAddress!, length: $0.count, options: .storageModeShared)
        }
      }
      guard let indices = upload(triangles) else { return nil }
      if opacity.isEmpty {
        // The saved viewer never needs hints. Keep its original float4 stride.
        guard let vertices = upload(mesh.vertices.map { SIMD4($0, Float.zero) }),
          let classes = upload(mesh.faces.map(\.classification)) else { return nil }
        self.vertices = vertices
        self.classes = classes
        fadedCount = 0
      } else {
        let prior = previous?.classes == nil ? previous : nil
        let blend = rule.hintBlend(elapsed: time - (prior?.hintTime ?? time))
        let packed = withExtendedLifetime(prior) {
          mesh.packedVertices(opacity: opacity, hints: hints, previous: prior?.scanVertices,
            blend: blend, rule: rule)
        }
        guard let packed, let vertices = upload(packed) else { return nil }
        self.vertices = vertices
        classes = nil
        fadedCount = packed.count { $0.fade < 1 }
      }
      self.indices = indices
    }
  }

  /// Only used on the render callback. Sample the original feed for every
  /// fragment so hidden layers cannot compound alpha under the closest face.
  public final class ScanMeshRenderer: @unchecked Sendable {
    private let vertex, fragment: any MTLFunction
    private let viewer: Bool
    private let state: any MTLDepthStencilState
    private var pipelines: [MTLPixelFormat: any MTLRenderPipelineState] = [:]
    private var failedFormats = Set<MTLPixelFormat>()
    private var depth, staging: (any MTLTexture)?
    private let logger = Logger(subsystem: "Hex", category: "ScanMesh")
    private struct Layout: Equatable {
      let format, usage: UInt
      let width, height: Int
      init(_ texture: any MTLTexture) {
        format = texture.pixelFormat.rawValue
        usage = texture.usage.rawValue
        width = texture.width
        height = texture.height
      }
    }
    private var sourceLayout, targetLayout: Layout?
    private var lastFadeLog = -Double.infinity

    public init(device: any MTLDevice, viewer: Bool = false) throws {
      let library = try device.makeDefaultLibrary(bundle: .module)
      let descriptor = MTLDepthStencilDescriptor()
      descriptor.depthCompareFunction = .less
      descriptor.isDepthWriteEnabled = true
      guard let state = device.makeDepthStencilState(descriptor: descriptor),
        let vertex = library.makeFunction(name: viewer ? "roomMeshVertex" : "scanMeshVertex"),
        let fragment = library.makeFunction(name: viewer ? "roomMeshFragment" : "scanMeshFragment")
      else { throw LiveSplatError.unavailable }
      self.state = state
      self.vertex = vertex
      self.fragment = fragment
      self.viewer = viewer
      // Preserve startup failure reporting for the saved viewer and warm up the
      // common scan formats on the mesh worker before the first render callback.
      pipelines[.bgra8Unorm] = try makePipeline(.bgra8Unorm)
      if !viewer { pipelines[.rgba16Float] = try makePipeline(.rgba16Float) }
    }

    // These formats all support floating-point shader colour. Never reinterpret an
    // unfamiliar attachment as BGRA8, even when it also occupies four bytes.
    private static func supported(_ format: MTLPixelFormat) -> Bool {
      switch format {
      case .bgra8Unorm, .bgra8Unorm_srgb, .rgba8Unorm, .rgba8Unorm_srgb, .rgba16Float,
        .rgb10a2Unorm, .bgr10a2Unorm, .bgr10_xr, .bgr10_xr_srgb, .bgra10_xr, .bgra10_xr_srgb:
        return true
      default: return false
      }
    }

    private func makePipeline(_ format: MTLPixelFormat) throws -> any MTLRenderPipelineState {
      let descriptor = MTLRenderPipelineDescriptor()
      descriptor.vertexFunction = vertex
      descriptor.fragmentFunction = fragment
      descriptor.colorAttachments[0].pixelFormat = format
      descriptor.depthAttachmentPixelFormat = .depth32Float
      return try vertex.device.makeRenderPipelineState(descriptor: descriptor)
    }

    private func pipeline(for format: MTLPixelFormat) -> (any MTLRenderPipelineState)? {
      if let cached = pipelines[format] { return cached }
      guard !failedFormats.contains(format) else { return nil }
      do {
        let value = try makePipeline(format)
        pipelines[format] = value
        return value
      } catch {
        failedFormats.insert(format)
        logger.error("Scan pipeline failed for format \(format.rawValue): \(error)")
        return nil
      }
    }

    private static func copy(_ source: any MTLTexture, to target: any MTLTexture,
      command: any MTLCommandBuffer)
    {
      guard source !== target, !source.isFramebufferOnly, !target.isFramebufferOnly,
        source.textureType == .type2D, target.textureType == .type2D,
        source.pixelFormat == target.pixelFormat, source.width == target.width,
        source.height == target.height, source.mipmapLevelCount == target.mipmapLevelCount,
        let blit = command.makeBlitCommandEncoder() else { return }
      blit.copy(from: source, to: target)
      blit.endEncoding()
    }

    // Allow compute-writable output textures that lack renderTarget usage.
    // In that case render into the identical format and copy the finished image.
    private func attachment(for target: any MTLTexture) -> (any MTLTexture)? {
      if target.usage.isEmpty || target.usage.contains(.renderTarget) { return target }
      if staging?.pixelFormat != target.pixelFormat || staging?.width != target.width
        || staging?.height != target.height
      {
        let d = MTLTextureDescriptor.texture2DDescriptor(
          pixelFormat: target.pixelFormat, width: target.width, height: target.height, mipmapped: false)
        d.storageMode = .private
        d.usage = .renderTarget
        staging = target.device.makeTexture(descriptor: d)
      }
      return staging
    }

    #if canImport(RealityKit) && os(iOS)
      public func composite(
        _ context: ARView.PostProcessContext, buffers: [ScanMeshBuffers],
        projectionView: simd_float4x4, rule: MeshCoverageRule, reduceMotion: Bool,
        planes: ScanCameraPlanes? = nil, cells: ScanCellBuffer? = nil
      ) {
        render(to: context.targetColorTexture, command: context.commandBuffer, buffers: buffers,
          projectionView: projectionView, camera: context.sourceColorTexture, rule: rule,
          planes: planes, cells: cells,
          time: ProcessInfo.processInfo.systemUptime, reduceMotion: reduceMotion)
      }
    #endif

    public func render(
      to target: any MTLTexture, command: any MTLCommandBuffer, buffers: [ScanMeshBuffers],
      projectionView: simd_float4x4, camera: (any MTLTexture)? = nil,
      rule: MeshCoverageRule = .init(), planes: ScanCameraPlanes? = nil, cells: ScanCellBuffer? = nil,
      cuts: [RoomSlab] = [],
      time: Double = 0, reduceMotion: Bool = false
    ) {
      if let camera {
        let input = Layout(camera), output = Layout(target)
        if input != sourceLayout || output != targetLayout {
          sourceLayout = input
          targetLayout = output
          logger.notice("Source format=\(input.format) \(input.width)x\(input.height) usage=\(input.usage) target format=\(output.format) \(output.width)x\(output.height) usage=\(output.usage)")
        }
      }
      func passthrough() {
        if let camera { Self.copy(camera, to: target, command: command) }
      }
      guard viewer == (camera == nil), target.textureType == .type2D,
        Self.supported(target.pixelFormat) else { return passthrough() }
      if let camera {
        guard camera !== target, camera.textureType == .type2D, !camera.isFramebufferOnly,
          camera.usage.isEmpty || camera.usage.contains(.shaderRead),
          Self.supported(camera.pixelFormat) else { return passthrough() }
      }
      guard let pipeline = pipeline(for: target.pixelFormat), let color = attachment(for: target)
      else { return passthrough() }
      if depth?.width != target.width || depth?.height != target.height {
        let d = MTLTextureDescriptor.texture2DDescriptor(
          pixelFormat: .depth32Float,
          width: target.width, height: target.height, mipmapped: false)
        d.usage = .renderTarget
        d.storageMode = .private
        depth = target.device.makeTexture(descriptor: d)
      }
      guard let depth else { return passthrough() }
      let pass = MTLRenderPassDescriptor()
      pass.colorAttachments[0].texture = color
      pass.colorAttachments[0].loadAction = camera == nil ? .clear : .dontCare
      pass.colorAttachments[0].clearColor = MTLClearColor(
        red: 0.018, green: 0.03, blue: 0.035, alpha: 1)
      pass.colorAttachments[0].storeAction = .store
      pass.depthAttachment.texture = depth
      pass.depthAttachment.clearDepth = 1
      pass.depthAttachment.loadAction = .clear
      pass.depthAttachment.storeAction = .dontCare
      guard let encoder = command.makeRenderCommandEncoder(descriptor: pass) else {
        return passthrough()
      }
      encoder.setRenderPipelineState(pipeline)
      if let camera {
        var size = SIMD2(Float(target.width), Float(target.height))
        encoder.setVertexBytes(&size, length: MemoryLayout<SIMD2<Float>>.stride, index: 2)
        let linear: Float
        switch target.pixelFormat {
        case .bgra8Unorm_srgb, .rgba8Unorm_srgb, .rgba16Float, .bgr10_xr_srgb, .bgra10_xr_srgb:
          linear = 1
        default: linear = 0
        }
        let age = time - (cells?.published ?? -.infinity)
        let pulse: Float = !reduceMotion && age >= 0 ? max(0, 1 - Float(age / 0.34)) : 0
        var style = (rule.stripeStyle, rule.edgeStyle, SIMD4(rule.red, rule.dotRadius),
          SIMD4(size.x, size.y, rule.crawlOffset(time: time, reduceMotion: reduceMotion), rule.stillDetail == nil ? 0 : 1),
          planes?.x ?? .zero, planes?.y ?? .zero, SIMD4<Float>(linear, pulse, 0, 0))
        withUnsafeBytes(of: &style) {
          encoder.setFragmentBytes($0.baseAddress!, length: $0.count, index: 0)
        }
        encoder.setFragmentTexture(planes?.luma ?? camera, index: 0)
        encoder.setFragmentTexture(planes?.chroma ?? camera, index: 1)

        // A zero-fade full-screen triangle supplies the camera everywhere, including
        // when source and output sizes or formats differ. Default depth writes are off.
        var background = (ScanVertex(SIMD3(-1, -1, 0), fade: -1),
          ScanVertex(SIMD3(3, -1, 0), fade: -1), ScanVertex(SIMD3(-1, 3, 0), fade: -1))
        withUnsafeBytes(of: &background) {
          encoder.setVertexBytes($0.baseAddress!, length: $0.count, index: 0)
        }
        var identity = matrix_identity_float4x4
        encoder.setVertexBytes(&identity, length: MemoryLayout<simd_float4x4>.stride, index: 1)
        encoder.setVertexBytes(&identity, length: MemoryLayout<simd_float4x4>.stride, index: 3)
        encoder.setVertexBytes(&identity, length: MemoryLayout<simd_float4x4>.stride, index: 6)
        var grid = cells?.grid ?? SIMD2<UInt32>.zero
        encoder.setVertexBytes(&grid, length: MemoryLayout<SIMD2<UInt32>>.stride, index: 4)
        if let cells {
          encoder.setVertexBuffer(cells.buffer, offset: 0, index: 5)
        } else {
          var empty = SIMD4<Int32>.zero
          encoder.setVertexBytes(&empty, length: MemoryLayout<SIMD4<Int32>>.stride, index: 5)
        }
        encoder.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
      } else {
        var count = UInt32(cuts.count)
        encoder.setFragmentBytes(&count, length: 4, index: 0)
        bindRoomCuts(cuts, encoder: encoder, vertex: false)
      }
      encoder.setDepthStencilState(state)
      var matrix = projectionView
      encoder.setVertexBytes(&matrix, length: MemoryLayout<simd_float4x4>.stride, index: 1)
      for buffer in buffers where (buffer.classes != nil) == viewer {
        if !viewer {
          var model = buffer.modelMatrix
          var lookup = buffer.coverageMatrix ?? model
          encoder.setVertexBytes(&lookup, length: MemoryLayout<simd_float4x4>.stride, index: 6)
          encoder.setVertexBytes(&model, length: MemoryLayout<simd_float4x4>.stride, index: 3)
        }
        if let classes = buffer.classes { encoder.setFragmentBuffer(classes, offset: 0, index: 2) }
        encoder.setVertexBuffer(buffer.vertices, offset: 0, index: 0)
        encoder.drawIndexedPrimitives(
          type: .triangle, indexCount: buffer.indices.length / 4,
          indexType: .uint32, indexBuffer: buffer.indices, indexBufferOffset: 0)
      }
      encoder.endEncoding()
      if color !== target { Self.copy(color, to: target, command: command) }
      if camera != nil, rule.stillDetail == nil, !buffers.isEmpty {
        let now = ProcessInfo.processInfo.systemUptime
        if now - lastFadeLog >= 1 {
          lastFadeLog = now
          let faded = buffers.reduce(0) { $0 + $1.fadedCount }
          let total = buffers.reduce(0) { $0 + $1.vertexCount }
          logger.notice("Submitted vertices with fade < 1: \(faded)/\(total)")
        }
      }
    }
  }
#endif
