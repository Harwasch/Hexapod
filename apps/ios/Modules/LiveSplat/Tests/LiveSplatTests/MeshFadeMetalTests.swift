#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal
  import Testing
  import simd
  @testable import LiveSplat

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func depthMaskFadesOneNegativeWorldCellToTheExactCamera() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let library = try await device.makeDefaultLibrary(bundle: .module)
    let pass = try CoverageMetalPass(device: device, library: library)
    let renderer = try ScanMeshRenderer(device: device)
    let camera = try texture(device, .bgra8Unorm)
    let target = try texture(device, .bgra8Unorm)
    let red = [UInt32](repeating: 0xffff0000, count: 32 * 32)
    red.withUnsafeBytes {
      camera.replace(region: MTLRegionMake2D(0, 0, 32, 32), mipmapLevel: 0,
        withBytes: $0.baseAddress!, bytesPerRow: 128)
    }
    let depth = try texture(device, .r32Float, size: 1, usage: .shaderRead)
    var distance: Float = 1.25
    depth.replace(region: MTLRegionMake2D(0, 0, 1, 1), mipmapLevel: 0, withBytes: &distance, bytesPerRow: 4)
    var map = ScanCoverage()
    let point = SIMD3<Float>(0, 0, -distance)
    for i in 0...4 {
      map.observe(point: point, normal: [0,0,1], camera: .zero, time: Double(i)/10, blurPixels: 0)
    }
    let cells = try #require(ScanCellBuffer(map, device: device))
    for t in [0.3, 0.425, 0.55] {
      let command = try #require(queue.makeCommandBuffer())
      let mask = try #require(pass.encode(command, depth: depth, world: matrix_identity_float4x4,
        intrinsics: [1,1,0.5,0.5], cells: cells, time: t))
      renderer.render(to: target, command: command, buffers: [], projectionView: matrix_identity_float4x4,
        camera: camera, mask: mask)
      await finish(command)
      let image = pixels(target)
      #expect(image.allSatisfy { $0 == image[0] })
      let rgb = CoverageAppearance.colour([1,0,0], opacity: map.opacity(at: point, time: t))
      #expect(image[0] == SIMD4<UInt16>((SIMD4(rgb, 1) * 255).rounded(.toNearestOrAwayFromZero)))
    }
  }

  private func clearMask(_ device: any MTLDevice) throws -> MTLTexture {
    let mask = try texture(device, .r8Unorm, size: 1, usage: .shaderRead)
    var value: UInt8 = 0
    mask.replace(region: MTLRegionMake2D(0, 0, 1, 1), mipmapLevel: 0, withBytes: &value, bytesPerRow: 1)
    return mask
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func cameraUsesInverseSensorMappingInsteadOfUnrelatedSource() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let renderer = try ScanMeshRenderer(device: device)
    let source = try texture(device, .bgra8Unorm)
    let target = try texture(device, .bgra8Unorm)
    let luma = try texture(device, .r8Unorm, size: 2, usage: .shaderRead)
    let chroma = try texture(device, .rg8Unorm, size: 1, usage: .shaderRead)
    var y = SIMD4<UInt8>(0, 255, 0, 255)
    var uv = SIMD2<UInt8>(128, 128)
    luma.replace(region: MTLRegionMake2D(0, 0, 2, 2), mipmapLevel: 0, withBytes: &y, bytesPerRow: 2)
    chroma.replace(region: MTLRegionMake2D(0, 0, 1, 1), mipmapLevel: 0, withBytes: &uv, bytesPerRow: 2)
    let planes = ScanCameraPlanes(luma: luma, chroma: chroma, x: SIMD3(0, 1, 0),
      y: SIMD3(-1, 0, 1), videoRange: false, rec709: false)
    let command = try #require(queue.makeCommandBuffer())
    renderer.render(to: target, command: command, buffers: [], projectionView: matrix_identity_float4x4,
      camera: source, planes: planes, mask: try clearMask(device))
    await finish(command)
    let image = pixels(target)
    #expect(image[16].x == 0 && image[31 * 32 + 16].x == 255)
  }

  private func finish(_ command: any MTLCommandBuffer) async {
    await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
      command.addCompletedHandler { _ in continuation.resume() }
      command.commit()
    }
    #expect(command.status == .completed)
  }

  private func texture(_ device: any MTLDevice, _ format: MTLPixelFormat, size: Int = 32,
    usage: MTLTextureUsage = [.renderTarget, .shaderRead]) throws -> any MTLTexture
  {
    let d = MTLTextureDescriptor.texture2DDescriptor(
      pixelFormat: format, width: size, height: size, mipmapped: false)
    d.storageMode = .shared
    d.usage = usage
    return try #require(device.makeTexture(descriptor: d))
  }

  // RGB codes are monotone in each format. Compare exact stored channels on covered faces,
  // including extended blue and non-opaque alpha on the half-float target.
  private func pixels(_ texture: any MTLTexture) -> [SIMD4<UInt16>] {
    let format = texture.pixelFormat
    let wide = format == .rgba16Float || format == .bgra10_xr || format == .bgra10_xr_srgb
    var words = [UInt32](repeating: 0, count: texture.width * texture.height * (wide ? 2 : 1))
    words.withUnsafeMutableBytes {
      texture.getBytes($0.baseAddress!, bytesPerRow: texture.width * (wide ? 8 : 4),
        from: MTLRegionMake2D(0, 0, texture.width, texture.height), mipmapLevel: 0)
    }
    return (0..<(texture.width * texture.height)).map { i -> SIMD4<UInt16> in
      if wide {
        let lo = words[i * 2], hi = words[i * 2 + 1]
        let v = SIMD4(UInt16(truncatingIfNeeded: lo), UInt16(lo >> 16),
          UInt16(truncatingIfNeeded: hi), UInt16(hi >> 16))
        return format == .rgba16Float ? v : SIMD4(v.z, v.y, v.x, v.w)
      }
      let p = words[i]
      if format == .bgr10_xr || format == .bgr10_xr_srgb {
        return SIMD4(UInt16((p >> 20) & 1023), UInt16((p >> 10) & 1023), UInt16(p & 1023), 0)
      }
      return SIMD4(UInt16((p >> 16) & 255), UInt16((p >> 8) & 255), UInt16(p & 255), UInt16(p >> 24))
    }
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func veilPreservesCameraIncludingAlpha() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let renderer = try ScanMeshRenderer(device: device)
    var formats: [MTLPixelFormat] = [.bgra8Unorm, .bgra8Unorm_srgb, .rgba16Float]
    if device.supportsFamily(.apple3) {
      formats += [.bgr10_xr, .bgr10_xr_srgb, .bgra10_xr, .bgra10_xr_srgb]
    }
    let emptyMask = try clearMask(device)
    for format in formats {
      let camera = try texture(device, format)
      let target = try texture(device, format)
      let setup = try #require(queue.makeCommandBuffer())
      let pass = MTLRenderPassDescriptor()
      pass.colorAttachments[0].texture = camera
      pass.colorAttachments[0].loadAction = .clear
      pass.colorAttachments[0].storeAction = .store
      pass.colorAttachments[0].clearColor = format == .rgba16Float
        ? MTLClearColor(red: 0.125, green: 0.5, blue: 1.25, alpha: 0.75)
        : MTLClearColor(red: 0, green: 1, blue: 1, alpha: 1)
      let clear = try #require(setup.makeRenderCommandEncoder(descriptor: pass))
      clear.endEncoding()
      await finish(setup)
      let original = pixels(camera)
      for index in 0...1 {
        let command = try #require(queue.makeCommandBuffer())
        renderer.render(to: target, command: command, buffers: [],
          projectionView: matrix_identity_float4x4, camera: camera, mask: index == 0 ? nil : emptyMask)
        await finish(command)
        let result = pixels(target)
        if index == 0 {
          let core = result[5 * 32 + 5], gap = result[11 * 32 + 10]
          #expect(core.x > original[0].x && core.y < original[0].y && core.z < original[0].z)
          #expect(gap.y < original[0].y && gap.z < original[0].z)
          #expect(result.allSatisfy { $0.w == original[0].w })
        } else {
          #expect(result == original, "Cleared veil must preserve camera for \(format)")
        }
      }
    }
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func clearedMaskPreservesScaledCameraTexels() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let renderer = try ScanMeshRenderer(device: device)
    let queue = try #require(device.makeCommandQueue())
    let camera = try texture(device, .bgra8Unorm, size: 2)
    let pattern: [UInt32] = [0xffff0000, 0xff00ff00, 0xff0000ff, 0xffffffff]
    pattern.withUnsafeBytes {
      camera.replace(region: MTLRegionMake2D(0, 0, 2, 2), mipmapLevel: 0,
        withBytes: $0.baseAddress!, bytesPerRow: 8)
    }
    let target = try texture(device, .rgba16Float, usage: .shaderWrite)
    let original = pixels(camera)
    do {
      let command = try #require(queue.makeCommandBuffer())
      renderer.render(to: target, command: command, buffers: [],
        projectionView: matrix_identity_float4x4, camera: camera, mask: try clearMask(device))
      await finish(command)
      let result = pixels(target)
      for i in result.indices {
        let expected = original[(i / 32 / 16) * 2 + (i % 32 / 16)]
        try #require(result[i] == (expected / 255) &* Float16(1).bitPattern)
      }
    }
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func unsupportedAttachmentCopiesCameraWithoutDrawing() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let renderer = try ScanMeshRenderer(device: device)
    let queue = try #require(device.makeCommandQueue())
    let camera = try texture(device, .r8Uint, size: 2)
    let target = try texture(device, .r8Uint, size: 2)
    let pattern: [UInt8] = [11, 29, 37, 83]
    pattern.withUnsafeBytes {
      camera.replace(region: MTLRegionMake2D(0, 0, 2, 2), mipmapLevel: 0,
        withBytes: $0.baseAddress!, bytesPerRow: 2)
    }
    let command = try #require(queue.makeCommandBuffer())
    renderer.render(to: target, command: command, buffers: [],
      projectionView: matrix_identity_float4x4, camera: camera)
    await finish(command)
    var result = [UInt8](repeating: 0, count: 4)
    result.withUnsafeMutableBytes {
      target.getBytes($0.baseAddress!, bytesPerRow: 2, from: MTLRegionMake2D(0, 0, 2, 2), mipmapLevel: 0)
    }
    #expect(result == pattern)
  }
#endif
