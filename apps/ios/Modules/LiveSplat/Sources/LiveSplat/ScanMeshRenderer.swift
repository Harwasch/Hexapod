#if canImport(RealityKit) && os(iOS)
  @preconcurrency import Metal
  @preconcurrency import RealityKit
  import simd

  /// Immutable buffers. Metal retains submitted resources until command completion.
  public struct MeshBuffers: @unchecked Sendable {
    fileprivate let vertices, indices: any MTLBuffer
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
    public init(device: any MTLDevice) throws {
      let library = try device.makeDefaultLibrary(bundle: .module)
      func pipeline(_ format: MTLPixelFormat) throws -> any MTLRenderPipelineState {
        let descriptor = MTLRenderPipelineDescriptor()
        descriptor.vertexFunction = library.makeFunction(name: "scanMeshVertex")
        descriptor.fragmentFunction = library.makeFunction(name: "scanMeshFragment")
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
      _ context: ARView.PostProcessContext, buffers: [MeshBuffers],
      projectionView: simd_float4x4, rule: MeshCoverageRule
    ) {
      let command = context.commandBuffer
      let target = context.targetColorTexture
      let blit = command.makeBlitCommandEncoder()
      blit?.copy(from: context.sourceColorTexture, to: target)
      blit?.endEncoding()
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
      pass.colorAttachments[0].loadAction = .load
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
      var style = SIMD4(rule.stripeWidth, rule.stripeAlpha, 0, 0)
      encoder.setFragmentBytes(&style, length: MemoryLayout<SIMD4<Float>>.stride, index: 0)
      encoder.setFragmentTexture(context.sourceColorTexture, index: 0)
      for buffer in buffers {
        encoder.setVertexBuffer(buffer.vertices, offset: 0, index: 0)
        encoder.drawIndexedPrimitives(
          type: .triangle, indexCount: buffer.indices.length / 4,
          indexType: .uint32, indexBuffer: buffer.indices, indexBufferOffset: 0)
      }
      encoder.endEncoding()
    }
  }
#endif
