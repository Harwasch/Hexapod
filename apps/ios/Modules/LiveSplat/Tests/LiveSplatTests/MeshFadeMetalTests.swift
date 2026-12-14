#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal
  import Testing
  import simd
  @testable import LiveSplat

  /// Magnify one voxel over the target. Keep the original geometry through all four bins.
  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func coverageReachesStripePixels() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let renderer = try ScanMeshRenderer(device: device)
    let descriptor = MTLTextureDescriptor.texture2DDescriptor(
      pixelFormat: .bgra8Unorm, width: 32, height: 32, mipmapped: false)
    descriptor.storageMode = .shared
    descriptor.usage = [.renderTarget, .shaderRead]
    let target = try #require(device.makeTexture(descriptor: descriptor))
    let camera = try #require(device.makeTexture(descriptor: descriptor))
    let black = [UInt32](repeating: 0, count: 32 * 32)
    black.withUnsafeBytes {
      camera.replace(region: MTLRegionMake2D(0, 0, 32, 32), mipmapLevel: 0,
        withBytes: $0.baseAddress!, bytesPerRow: 32 * 4)
    }
    let mesh = ScanMesh(vertices: [.zero, SIMD3(0.04, 0, 0), SIMD3(0, 0.04, 0)],
      faces: [.init(SIMD3(0, 1, 2), classification: 0)])
    var buffer = try #require(ScanMeshBuffers(mesh, opacity: [1, 1, 1], device: device))
    let matrix = simd_float4x4(columns: (
      SIMD4(100, 0, 0, 0), SIMD4(0, 100, 0, 0), SIMD4(0, 0, 1, 0), SIMD4(-1, -1, 0.5, 1)))
    func redExcess(_ x: Int, _ y: Int) -> Int {
      var bgra = SIMD4<UInt8>.zero
      target.getBytes(&bgra, bytesPerRow: 4, from: MTLRegionMake2D(x, y, 1, 1), mipmapLevel: 0)
      return Int(bgra.z) - Int(bgra.y)
    }
    var coverage = MeshCoverage()
    var reds: [Int] = []
    let cameras: [SIMD3<Float>] = [SIMD3(0, 0, 1), SIMD3(0, 0, 1), SIMD3(0.7, 0, 1),
      SIMD3(-0.7, 0, 1), SIMD3(0, 0.7, 1)]
    for (frame, position) in cameras.enumerated() {
      coverage.observe(point: .zero, normal: SIMD3(0, 0, 1), camera: position,
        time: Double(frame), blurPixels: frame == 0 ? 3 : 0)
      let previous = buffer
      buffer.refreshFade(from: coverage)
      #expect(buffer.fadedCount == (frame == 0 ? 0 : 3))
      #expect(previous.fadedCount == (frame < 2 ? 0 : 3))
      let command = try #require(queue.makeCommandBuffer())
      renderer.render(to: target, command: command, buffers: [buffer],
        projectionView: matrix, camera: camera)
      await finish(command)
      reds.append(redExcess(3, 3))
      #expect(redExcess(10, 10) == reds[frame])
      #expect(redExcess(6, 7) == 0)
    }
    // A full line adds 80% of the red-green difference (232 - 37), rounded to bytes.
    #expect(reds == [156, 117, 78, 39, 0])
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

  private func triangle(_ device: any MTLDevice, fade: Float, z: Float = 0.5) throws -> ScanMeshBuffers {
    let mesh = ScanMesh(vertices: [SIMD3(-1, -1, z), SIMD3(3, -1, z), SIMD3(-1, 3, z)],
      faces: [.init(SIMD3(0, 1, 2), classification: 0)])
    return try #require(ScanMeshBuffers(mesh, opacity: [fade, fade, fade], device: device))
  }

  // RGB codes are monotone in each format. Compare exact stored channels in gaps,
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
  func cameraSurvivesCoveredFacesAndStripeGaps() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let renderer = try ScanMeshRenderer(device: device)
    var formats: [MTLPixelFormat] = [.bgra8Unorm, .bgra8Unorm_srgb, .rgba16Float]
    if device.supportsFamily(.apple3) {
      formats += [.bgr10_xr, .bgr10_xr_srgb, .bgra10_xr, .bgra10_xr_srgb]
    }
    let covered = try triangle(device, fade: 0)
    let fresh = try triangle(device, fade: 1, z: 0.75)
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
      for (index, layers) in [[fresh], [covered], [fresh, covered], [covered, fresh]].enumerated() {
        let command = try #require(queue.makeCommandBuffer())
        renderer.render(to: target, command: command, buffers: layers,
          projectionView: matrix_identity_float4x4, camera: camera)
        await finish(command)
        let result = pixels(target)
        if index == 0 {
          for i in result.indices {
            let position = Double(i % 32 + i / 32 + 1) / sqrt(2.0)
            let distance = abs(position.truncatingRemainder(dividingBy: 10) - 5)
            let a = original[i], b = result[i]
            if b != a {
              // A 1.5 px half-width with a 0.6 px smoothstep on each side.
              // The antialiased fringe can quantize back to the original in some channels.
              try #require(distance < 2.1 && b.x >= a.x && b.y <= a.y && b.z <= a.z && b.w == a.w)
              if distance <= 0.9 { try #require(b.x > a.x && b.y < a.y && b.z < a.z) }
            } else {
              try #require(distance > 0.9)
            }
          }
        } else {
          #expect(result == original, "Covered foreground must hide rear stripes for \(format)")
        }
      }
    }
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func scaledCameraUsesTheSameTexelsInsideAndOutsideMesh() async throws {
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
    let covered = try triangle(device, fade: 0)
    for layers in [[], [covered]] {
      let command = try #require(queue.makeCommandBuffer())
      renderer.render(to: target, command: command, buffers: layers,
        projectionView: matrix_identity_float4x4, camera: camera)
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
    renderer.render(to: target, command: command, buffers: [try triangle(device, fade: 1)],
      projectionView: matrix_identity_float4x4, camera: camera)
    await finish(command)
    var result = [UInt8](repeating: 0, count: 4)
    result.withUnsafeMutableBytes {
      target.getBytes($0.baseAddress!, bytesPerRow: 2, from: MTLRegionMake2D(0, 0, 2, 2), mipmapLevel: 0)
    }
    #expect(result == pattern)
  }
#endif
