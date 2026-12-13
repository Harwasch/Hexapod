#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal

  /// Single writer, one sort command in flight. The final scatter writes the
  /// inactive slot's indices directly. Draws never bind radix scratch.
  final class SplatRadix {
    private let depth, histogram, prefix, scatter: any MTLComputePipelineState
    private let a, b, offsets: any MTLBuffer

    init(device: any MTLDevice, capacity: Int) throws {
      let library = try device.makeDefaultLibrary(bundle: .module)
      func pipeline(_ name: String) throws -> any MTLComputePipelineState {
        guard let function = library.makeFunction(name: name) else { throw LiveSplatError.unavailable }
        let p = try device.makeComputePipelineState(function: function)
        guard p.threadExecutionWidth == 32, p.maxTotalThreadsPerThreadgroup >= 256
        else { throw LiveSplatError.unavailable }
        return p
      }
      depth = try pipeline("splatDepth")
      histogram = try pipeline("splatHistogram")
      prefix = try pipeline("splatPrefix")
      scatter = try pipeline("splatScatter")
      func scratch(_ length: Int) throws -> any MTLBuffer {
        guard let buffer = device.makeBuffer(length: length, options: .storageModePrivate)
        else { throw LiveSplatError.unavailable }
        return buffer
      }
      a = try scratch(8 * capacity)
      b = try scratch(8 * capacity)
      offsets = try scratch(64 * ((capacity + 255) / 256 + 1))
    }

    func encode(_ command: any MTLCommandBuffer, points: any MTLBuffer, order: any MTLBuffer,
      count: Int, back: SIMD3<Float>) throws {
      guard count > 0, count <= a.length / 8, count <= points.length / 32, count <= order.length / 4,
        let e = command.makeComputeCommandEncoder() else { throw LiveSplatError.unavailable }
      let groups = (count + 255) / 256
      func dispatch(_ state: any MTLComputePipelineState, _ width: Int) {
        e.setComputePipelineState(state)
        e.dispatchThreadgroups(MTLSize(width: width, height: 1, depth: 1),
          threadsPerThreadgroup: MTLSize(width: 256, height: 1, depth: 1))
        e.memoryBarrier(scope: .buffers)
      }
      var settings = SIMD4<UInt32>(UInt32(count), UInt32(groups), 0, 0)
      var direction = SIMD4(back, Float(0))
      e.setBuffer(points, offset: 0, index: 0)
      e.setBuffer(a, offset: 0, index: 1)
      e.setBytes(&settings, length: 16, index: 2)
      e.setBytes(&direction, length: 16, index: 3)
      dispatch(depth, groups)
      e.setBuffer(offsets, offset: 0, index: 3)
      e.setBuffer(order, offset: 0, index: 4)
      for digit in 0..<8 {
        let even = digit.isMultiple(of: 2)
        e.setBuffer(even ? a : b, offset: 0, index: 0)
        e.setBuffer(even ? b : a, offset: 0, index: 1)
        settings.z = UInt32(4 * digit)
        e.setBytes(&settings, length: 16, index: 2)
        dispatch(histogram, groups)
        dispatch(prefix, 16)
        dispatch(scatter, groups)
      }
      e.endEncoding()
    }
  }
#endif
