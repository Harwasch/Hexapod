#if canImport(RealityKit) && os(iOS)
  @preconcurrency import Metal
  @preconcurrency import RealityKit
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

  /// Immutable buffers. Metal retains submitted resources until command completion.
  public struct ScanMeshBuffers: @unchecked Sendable {
    public var vertexCount: Int { vertices.length / MemoryLayout<SIMD4<Float>>.stride }
    private var fadeRevision = -1
    fileprivate private(set) var vertices: any MTLBuffer
    fileprivate let indices: any MTLBuffer
    fileprivate let classes: (any MTLBuffer)?
    public mutating func refreshFade(from coverage: MeshCoverage) {
      guard classes == nil, fadeRevision != coverage.fadeRevision else { return }
      let points = UnsafeBufferPointer(
        start: vertices.contents().assumingMemoryBound(to: SIMD4<Float>.self), count: vertexCount)
      if let updated = coverage.refreshedVertices(points) {
        let replacement = updated.withUnsafeBytes {
          vertices.device.makeBuffer(bytes: $0.baseAddress!, length: $0.count, options: .storageModeShared)
        }
        guard let replacement else { return }
        vertices = replacement
      }
      fadeRevision = coverage.fadeRevision
    }

    public init?(_ mesh: ScanMesh, opacity: [Float], device: any MTLDevice) {
      guard !mesh.faces.isEmpty, !mesh.vertices.isEmpty,
        opacity.isEmpty || opacity.count == mesh.vertices.count
      else { return nil }
      let points = mesh.vertices.indices.map { i in
        SIMD4(mesh.vertices[i], opacity.isEmpty ? 0 : opacity[i])
      }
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
      guard let vertices = upload(points), let indices = upload(triangles) else { return nil }
      classes = opacity.isEmpty ? upload(mesh.faces.map(\.classification)) : nil
      if opacity.isEmpty && classes == nil { return nil }
      self.vertices = vertices
      self.indices = indices
    }
  }

  /// Only used on the render callback. Sample the original feed for every
  /// fragment so hidden layers cannot compound alpha under the closest face.
  public final class ScanMeshRenderer: @unchecked Sendable {
    private let standard, hdr: any MTLRenderPipelineState
    private let state: any MTLDepthStencilState
    private var depth: (any MTLTexture)?
    public init(device: any MTLDevice, viewer: Bool = false) throws {
      let library = try device.makeDefaultLibrary(bundle: .module)
      func pipeline(_ format: MTLPixelFormat) throws -> any MTLRenderPipelineState {
        let descriptor = MTLRenderPipelineDescriptor()
        descriptor.vertexFunction = library.makeFunction(name: "scanMeshVertex")
        descriptor.fragmentFunction = library.makeFunction(
          name: viewer ? "roomMeshFragment" : "scanMeshFragment")
        descriptor.colorAttachments[0].pixelFormat = format
        descriptor.depthAttachmentPixelFormat = .depth32Float
        return try device.makeRenderPipelineState(descriptor: descriptor)
      }
      standard = try pipeline(.bgra8Unorm)
      hdr = try pipeline(.rgba16Float)
      let descriptor = MTLDepthStencilDescriptor()
      descriptor.depthCompareFunction = .less
      descriptor.isDepthWriteEnabled = true
      guard let state = device.makeDepthStencilState(descriptor: descriptor) else {
        throw LiveSplatError.unavailable
      }
      self.state = state
    }

    public func composite(
      _ context: ARView.PostProcessContext, buffers: [ScanMeshBuffers],
      projectionView: simd_float4x4, rule: MeshCoverageRule
    ) {
      let command = context.commandBuffer
      let target = context.targetColorTexture
      let blit = command.makeBlitCommandEncoder()
      blit?.copy(from: context.sourceColorTexture, to: target)
      blit?.endEncoding()
      render(
        to: target, command: command, buffers: buffers, projectionView: projectionView,
        camera: context.sourceColorTexture, rule: rule)
    }

    public func render(
      to target: any MTLTexture, command: any MTLCommandBuffer, buffers: [ScanMeshBuffers],
      projectionView: simd_float4x4, camera: (any MTLTexture)? = nil,
      rule: MeshCoverageRule = .init(), cuts: [RoomSlab] = []
    ) {
      guard !buffers.isEmpty else { return }
      if depth?.width != target.width || depth?.height != target.height {
        let d = MTLTextureDescriptor.texture2DDescriptor(
          pixelFormat: .depth32Float,
          width: target.width, height: target.height, mipmapped: false)
        d.usage = .renderTarget
        d.storageMode = .private
        depth = target.device.makeTexture(descriptor: d)
      }
      guard let depth else { return }
      let pass = MTLRenderPassDescriptor()
      pass.colorAttachments[0].texture = target
      pass.colorAttachments[0].loadAction = camera == nil ? .clear : .load
      pass.colorAttachments[0].clearColor = MTLClearColor(
        red: 0.018, green: 0.03, blue: 0.035, alpha: 1)
      pass.colorAttachments[0].storeAction = .store
      pass.depthAttachment.texture = depth
      pass.depthAttachment.clearDepth = 1
      pass.depthAttachment.loadAction = .clear
      pass.depthAttachment.storeAction = .dontCare
      guard let encoder = command.makeRenderCommandEncoder(descriptor: pass) else { return }
      encoder.setRenderPipelineState(target.pixelFormat == .rgba16Float ? hdr : standard)
      encoder.setDepthStencilState(state)
      var matrix = projectionView
      encoder.setVertexBytes(&matrix, length: MemoryLayout<simd_float4x4>.stride, index: 1)
      if let camera {
        var style = SIMD4(rule.stripeWidth, rule.stripeAlpha, 0, 0)
        encoder.setFragmentBytes(&style, length: MemoryLayout<SIMD4<Float>>.stride, index: 0)
        encoder.setFragmentTexture(camera, index: 0)
      } else {
        var count = UInt32(cuts.count)
        encoder.setFragmentBytes(&count, length: 4, index: 0)
        bindRoomCuts(cuts, encoder: encoder, vertex: false)
      }
      for buffer in buffers {
        if let classes = buffer.classes { encoder.setFragmentBuffer(classes, offset: 0, index: 2) }
        encoder.setVertexBuffer(buffer.vertices, offset: 0, index: 0)
        encoder.drawIndexedPrimitives(
          type: .triangle, indexCount: buffer.indices.length / 4,
          indexType: .uint32, indexBuffer: buffer.indices, indexBufferOffset: 0)
      }
      encoder.endEncoding()
    }
  }
#endif
