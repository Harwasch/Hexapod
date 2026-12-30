#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal
  import OSLog
  #if canImport(RealityKit) && os(iOS)
    @preconcurrency import RealityKit
  #endif
  import simd

  extension MTLClearColor {
    /// Match the app ground on the saved viewer's BGRA8Unorm surface.
    public static var scanGround: MTLClearColor {
      MTLClearColor(red: 14 / 255, green: 15 / 255, blue: 15 / 255, alpha: 1)
    }
  }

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

  extension MTLPixelFormat {
    // Shaders read and write linear colour in these. All others hold display values.
    var holdsLinearColour: Bool {
      switch self {
      case .bgra8Unorm_srgb, .rgba8Unorm_srgb, .rgba16Float, .bgr10_xr_srgb, .bgra10_xr_srgb: true
      default: false
      }
    }
  }

  public struct ScanCameraPlanes {
    fileprivate let luma, chroma: (any MTLTexture)?
    fileprivate let x, y: SIMD4<Float>

    // RealityKit supplies colour when the camera planes aren't 8-bit YCbCr.
    // Keep the sensor transform for the depth mask in either case.
    public init(x: SIMD3<Float>, y: SIMD3<Float>) {
      self.luma = nil
      self.chroma = nil
      self.x = SIMD4(x, 0)
      self.y = SIMD4(y, 0)
    }

    public init(luma: any MTLTexture, chroma: any MTLTexture, x: SIMD3<Float>, y: SIMD3<Float>,
      videoRange: Bool, rec709: Bool)
    {
      self.luma = luma
      self.chroma = chroma
      self.x = SIMD4(x, videoRange ? 2 : 1)
      self.y = SIMD4(y, rec709 ? 1 : 0)
    }
  }

  /// Saved mesh rendering is independent of the live depth overlay.
  public struct ScanMeshBuffers: @unchecked Sendable {
    fileprivate let vertices: any MTLBuffer
    fileprivate let indices: any MTLBuffer
    fileprivate let classes: any MTLBuffer
    public init?(_ mesh: ScanMesh, device: any MTLDevice) {
      guard !mesh.faces.isEmpty, !mesh.vertices.isEmpty else { return nil }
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
      guard let vertices = upload(mesh.vertices.map { SIMD4($0, Float.zero) }),
        let classes = upload(mesh.faces.map(\.classification)) else { return nil }
      self.vertices = vertices
      self.classes = classes
      self.indices = indices
    }
  }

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
    private let coverage: CoverageMetalPass?

    public init(device: any MTLDevice, viewer: Bool = false) throws {
      let library = try device.makeDefaultLibrary(bundle: .module)
      coverage = viewer ? nil : try CoverageMetalPass(device: device, library: library)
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
      public func composite(_ context: ARView.PostProcessContext, planes: ScanCameraPlanes?,
        depth: (any MTLTexture)?, world: simd_float4x4, intrinsics: SIMD4<Float>,
        cells: ScanCellBuffer?, time: Double)
      {
        var mask: (any MTLTexture)?
        if let depth, let cells {
          mask = coverage?.encode(context.commandBuffer, depth: depth, world: world,
            intrinsics: intrinsics, cells: cells, time: time)
        }
        render(to: context.targetColorTexture, command: context.commandBuffer, buffers: [],
          projectionView: matrix_identity_float4x4, camera: context.sourceColorTexture,
          planes: planes, mask: mask)
      }
    #endif

    public func render(
      to target: any MTLTexture, command: any MTLCommandBuffer, buffers: [ScanMeshBuffers],
      projectionView: simd_float4x4, camera: (any MTLTexture)? = nil,
      planes: ScanCameraPlanes? = nil, mask: (any MTLTexture)? = nil, cuts: [RoomSlab] = []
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
      pass.colorAttachments[0].clearColor = .scanGround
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
        let linear: Float = target.pixelFormat.holdsLinearColour ? 1 : 0
        var style = (SIMD4(Float(target.width), Float(target.height), linear, mask == nil ? 0 : 1),
          planes?.x ?? SIMD4(1, 0, 0, 0), planes?.y ?? SIMD4(0, 1, 0, 0), CoverageAppearance.luma)
        withUnsafeBytes(of: &style) {
          encoder.setFragmentBytes($0.baseAddress!, length: $0.count, index: 0)
        }
        encoder.setFragmentTexture(planes?.luma ?? camera, index: 0)
        encoder.setFragmentTexture(planes?.chroma ?? camera, index: 1)
        encoder.setFragmentTexture(mask ?? camera, index: 2)
        encoder.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
      } else {
        var count = UInt32(cuts.count)
        encoder.setFragmentBytes(&count, length: 4, index: 0)
        bindRoomCuts(cuts, encoder: encoder, vertex: false)
      }
      encoder.setDepthStencilState(state)
      var matrix = projectionView
      encoder.setVertexBytes(&matrix, length: MemoryLayout<simd_float4x4>.stride, index: 1)
      for buffer in buffers where viewer {
        encoder.setFragmentBuffer(buffer.classes, offset: 0, index: 2)
        encoder.setVertexBuffer(buffer.vertices, offset: 0, index: 0)
        encoder.drawIndexedPrimitives(
          type: .triangle, indexCount: buffer.indices.length / 4,
          indexType: .uint32, indexBuffer: buffer.indices, indexBufferOffset: 0)
      }
      encoder.endEncoding()
      if color !== target { Self.copy(color, to: target, command: command) }
    }
  }
#endif
