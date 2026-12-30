#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal
  import Testing
  import simd
  @testable import LiveSplat

  private func snapshots(_ device: any MTLDevice) throws -> (ScanCellBuffer, ScanCellBuffer) {
    var map = ScanCoverage()
    for t in [0.0, 0.125, 0.25] {
      map.observe(point: [0,0,-1.25], normal: [0,0,1], camera: .zero,
        time: t, blurPixels: 0)
    }
    let first = try #require(map.publish(at: 0.25, { ScanCellBuffer($0, device: device) }))
    map.observe(point: [0,0,-1.25], normal: [0,0,1], camera: [0.1,0,0], time: 0.75, blurPixels: 0)
    let second = try #require(map.publish(at: 0.75, { ScanCellBuffer($0, device: device) }))
    return (first, second)
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func tintPublicationKeepsInFlightBuffersImmutable() throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let (first, second) = try snapshots(device)
    #expect(first.pending.contents().load(as: UInt32.self).nonzeroBitCount == 1)
    #expect(second.pending.contents().load(as: UInt32.self) == 0)
    #expect(first.tint.mask == 0 && second.tint.mask > 0)
    #expect(Data(bytes: first.buffer.contents(), count: first.buffer.length)
      == Data(bytes: second.buffer.contents(), count: second.buffer.length))
  }

  // Resolve a real 1×1 depth mask and read back the displayed camera pixel.
  private func pixel(at time: Double, splat: Bool = false) async throws -> SIMD4<UInt8> {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let library = try await device.makeDefaultLibrary(bundle: .module)
    let pass = try CoverageMetalPass(device: device, library: library)
    let (first, second) = try snapshots(device)
    func texture(_ format: MTLPixelFormat, _ usage: MTLTextureUsage) throws -> any MTLTexture {
      let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: format, width: 1, height: 1, mipmapped: false)
      d.storageMode = .shared
      d.usage = usage
      return try #require(device.makeTexture(descriptor: d))
    }
    let camera = try texture(.rgba8Unorm, .shaderRead)
    let depth = try texture(.r32Float, .shaderRead)
    let target = try texture(.rgba8Unorm, splat ? .shaderWrite : .renderTarget)
    let region = MTLRegionMake2D(0, 0, 1, 1)
    var grey = SIMD4<UInt8>(128,128,128,192)
    var distance: Float = 1.25
    camera.replace(region: region, mipmapLevel: 0, withBytes: &grey, bytesPerRow: 4)
    depth.replace(region: region, mipmapLevel: 0, withBytes: &distance, bytesPerRow: 4)
    let command = try #require(queue.makeCommandBuffer())
    let mask = try #require(pass.encode(command, depth: depth, world: matrix_identity_float4x4,
      intrinsics: [1,1,0.5,0.5], cells: time < 0.75 ? first : second, time: time))
    if !splat {
      let renderer = try ScanMeshRenderer(device: device)
      renderer.render(to: target, command: command, buffers: [], projectionView: matrix_identity_float4x4,
        camera: camera, mask: mask)
    }
    #if canImport(RealityKit) && os(iOS)
      if splat {
        let function = try #require(library.makeFunction(name: "compositeScanPreview"))
        let pipeline = try await device.makeComputePipelineState(function: function)
        let encoder = try #require(command.makeComputeCommandEncoder())
        var u = PreviewUniforms(world: matrix_identity_float4x4, view: matrix_identity_float4x4,
          intrinsics: .zero, displayX: .zero, displayY: .zero, inverseX: [1,0,0,0], inverseY: [0,1,0,0],
          dimensions: SIMD4(repeating: 1), settings: .zero, flags: .zero)
        var luma = CoverageAppearance.luma
        var mode: UInt32 = 2
        encoder.setComputePipelineState(pipeline)
        encoder.setBytes(&u, length: MemoryLayout<PreviewUniforms>.stride, index: 0)
        encoder.setBytes(&luma, length: MemoryLayout<SIMD4<Float>>.stride, index: 1)
        encoder.setBytes(&mode, length: MemoryLayout<UInt32>.stride, index: 2)
        for (i, input) in [camera, target, camera, mask].enumerated() { encoder.setTexture(input, index: i) }
        let one = MTLSize(width: 1, height: 1, depth: 1)
        encoder.dispatchThreads(one, threadsPerThreadgroup: one)
        encoder.endEncoding()
      }
    #endif
    await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
      command.addCompletedHandler { _ in done.resume() }
      command.commit()
    }
    try #require(command.status == .completed)
    var rgba = SIMD4<UInt8>.zero
    target.getBytes(&rgba, bytesPerRow: 4, from: region, mipmapLevel: 0)
    return rgba
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func meshWashWaitsForRevealedColourAndPreservesAlpha() async throws {
    let veil = try await pixel(at: 0.25)
    #expect(veil.x == veil.y && veil.y == veil.z && veil.w == 192)
    let revealed = try await pixel(at: 0.5)
    #expect(revealed == [109,128,147,192])
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func tintFadeReturnsToExactCameraWithoutAnotherUpload() async throws {
    let middle = try await pixel(at: 0.875)
    let end = try await pixel(at: 1)
    #expect(middle == [118,128,138,192])
    #expect(end == [128,128,128,192])
  }

  #if canImport(RealityKit) && os(iOS)
    @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
    func splatPreviewUsesTheSameCameraWash() async throws {
      let revealed = try await pixel(at: 0.5, splat: true)
      let end = try await pixel(at: 1, splat: true)
      #expect(revealed == [109,128,147,192])
      #expect(end == [128,128,128,192])
    }
  #endif
#endif
