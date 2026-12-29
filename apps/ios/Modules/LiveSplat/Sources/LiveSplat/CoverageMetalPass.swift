#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal
  import simd

  /// Published only when new cells clear. In-flight commands retain the old buffer.
  public struct ScanCellBuffer: @unchecked Sendable {
    let buffer: any MTLBuffer
    let origin: Double
    let count: Int

    public init?(_ map: ScanCoverage, device: any MTLDevice) {
      guard let origin = map.origin, let buffer = map.slots.withUnsafeBytes({
        device.makeBuffer(bytes: $0.baseAddress!, length: $0.count, options: .storageModeShared)
      }) else { return nil }
      self.origin = origin
      self.buffer = buffer
      count = map.slots.count
    }
  }

  /// Resolve once per depth pixel, then upsample the mask linearly. The camera
  /// and depth use the same frame, even between updates of the coverage map.
  final class CoverageMetalPass {
    private let pipeline: any MTLComputePipelineState
    private var mask: (any MTLTexture)?

    init(device: any MTLDevice, library: any MTLLibrary) throws {
      guard let function = library.makeFunction(name: "scanCoverageMask") else {
        throw LiveSplatError.unavailable
      }
      pipeline = try device.makeComputePipelineState(function: function)
    }

    func encode(_ command: any MTLCommandBuffer, depth: any MTLTexture, world: simd_float4x4,
      intrinsics: SIMD4<Float>, cells: ScanCellBuffer, time: Double) -> (any MTLTexture)?
    {
      if mask?.width != depth.width || mask?.height != depth.height {
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .r16Float,
          width: depth.width, height: depth.height, mipmapped: false)
        d.usage = [.shaderRead, .shaderWrite]
        d.storageMode = .private
        mask = pipeline.device.makeTexture(descriptor: d)
      }
      guard let mask, let encoder = command.makeComputeCommandEncoder() else { return nil }
      var pose = world, k = intrinsics
      var style = CoverageUniforms(time: time, origin: cells.origin, slotCount: cells.count)
      encoder.setComputePipelineState(pipeline)
      encoder.setBuffer(cells.buffer, offset: 0, index: 0)
      encoder.setBytes(&style, length: MemoryLayout<CoverageUniforms>.stride, index: 1)
      encoder.setBytes(&pose, length: MemoryLayout<simd_float4x4>.stride, index: 2)
      encoder.setBytes(&k, length: MemoryLayout<SIMD4<Float>>.stride, index: 3)
      encoder.setTexture(depth, index: 0)
      encoder.setTexture(mask, index: 1)
      encoder.dispatchThreads(MTLSize(width: depth.width, height: depth.height, depth: 1),
        threadsPerThreadgroup: MTLSize(width: 8, height: 8, depth: 1))
      encoder.endEncoding()
      return mask
    }
  }
#endif
