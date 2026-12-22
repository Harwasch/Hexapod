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
    func red(_ x: Int, _ y: Int) -> Int {
      var bgra = SIMD4<UInt8>.zero
      target.getBytes(&bgra, bytesPerRow: 4, from: MTLRegionMake2D(x, y, 1, 1), mipmapLevel: 0)
      return Int(bgra.z)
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
      reds.append(red(5, 5))
      #expect(red(16, 17) == reds[frame])
      #expect(red(10, 11) == 0)
    }
    // The core fades by one quarter per useful bin.
    #expect(reds == [232, 174, 116, 58, 0])

    // The same attachment path renders model states with just an edge at green.
    var colours: [SIMD4<UInt16>] = []
    for fade: Float in [1, 0.5, 0] {
      let command = try #require(queue.makeCommandBuffer())
      renderer.render(to: target, command: command, buffers: [try triangle(device, fade: fade)],
        projectionView: matrix_identity_float4x4, camera: camera, rule: .model())
      await finish(command)
      let image = pixels(target)
      colours.append(image[16 * 32 + 16])
      if fade == 0 { #expect(image[16 * 32].y > image[16 * 32].x) }
    }
    #expect(colours[0].x > colours[0].y)
    #expect(colours[1].y > colours[0].y && colours[1].x > colours[1].y)
    #expect(colours[2] == .zero)
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func modelColoursUseTheCurrentAnchorAndCommittedTableOnTheNextDraw() async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let renderer = try ScanMeshRenderer(device: device)
    let camera = try texture(device, .bgra8Unorm)
    let target = try texture(device, .bgra8Unorm)
    let black = [UInt32](repeating: 0, count: 32 * 32)
    black.withUnsafeBytes {
      camera.replace(region: MTLRegionMake2D(0, 0, 32, 32), mipmapLevel: 0,
        withBytes: $0.baseAddress!, bytesPerRow: 128)
    }
    // Local vertices all land inside one negative world cell after correction.
    let mesh = ScanMesh(vertices: [.zero, SIMD3(0.04, 0, 0), SIMD3(0, 0.04, 0)],
      faces: [.init(SIMD3(0, 1, 2), classification: 0)])
    var batch = try #require(ScanMeshBuffers(local: mesh, device: device))
    let point = SIMD3<Float>(-0.045, -0.045, -0.025)
    let vp = simd_float4x4(columns: (
      SIMD4(100, 0, 0, 0), SIMD4(0, 100, 0, 0), SIMD4(0, 0, 1, 0), SIMD4(3.5, 3.5, 0.525, 1)))
    var coverage = MeshCoverage(rule: .model())
    func draw(_ batch: ScanMeshBuffers, _ map: MeshCoverage) async throws -> [SIMD4<UInt16>] {
      let cells = try #require(ScanCellBuffer(map, device: device))
      let command = try #require(queue.makeCommandBuffer())
      renderer.render(to: target, command: command, buffers: [batch], projectionView: vp,
        camera: camera, rule: .model(), cells: cells)
      await finish(command)
      return pixels(target)
    }
    let before = try await draw(batch, coverage)
    #expect(before[512] == .zero)
    batch.modelMatrix.columns.3 = SIMD4(point, 1)
    let red = try await draw(batch, coverage)
    #expect(red[512].x > red[512].y)
    for (i, x) in [Float(0), 0.01, 0.4].enumerated() {
      coverage.still(point: point, normal: SIMD3(0, 0, 1), camera: point + SIMD3(x, 0, 1),
        time: Double(i), focalPixels: 2830, blurPixels: 1, commit: true)
      let image = try await draw(batch, coverage)
      if i < 2 {
        #expect(image[512].x > image[512].y && image[512].y > red[512].y)
      } else {
        #expect(image[512].y > image[512].x)
        #expect(image[528] == .zero)
        // A render frame corrects depth by two cells before the worker
        // publishes the re-keyed table. Screen XY and the credit are stable.
        batch.coverageMatrix = batch.modelMatrix
        batch.modelMatrix.columns.3.z += 0.1
        let corrected = try await draw(batch, coverage)
        #expect(corrected[512].y > corrected[512].x)
        #expect(corrected[528] == .zero)
      }
    }
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func modelCameraUsesInverseSensorMappingInsteadOfUnrelatedSource() async throws {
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
      camera: source, rule: .model(), planes: planes)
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

  private func triangle(_ device: any MTLDevice, fade: Float, z: Float = 0.5,
    hint: MeshHint = .diagonal, rightFade: Float? = nil) throws -> ScanMeshBuffers
  {
    let mesh = ScanMesh(vertices: [SIMD3(-1, -1, z), SIMD3(3, -1, z), SIMD3(-1, 3, z)],
      faces: [.init(SIMD3(0, 1, 2), classification: 0)])
    return try #require(ScanMeshBuffers(mesh, opacity: [fade, rightFade ?? fade, fade],
      device: device, hints: [hint, hint, hint]))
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

  private func overlay(_ hint: MeshHint, time: Double = 0, reduceMotion: Bool = false,
    matrix: simd_float4x4 = matrix_identity_float4x4, gradient: Bool = false) async throws -> [SIMD4<UInt16>]
  {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let renderer = try ScanMeshRenderer(device: device)
    let camera = try texture(device, .bgra8Unorm)
    let target = try texture(device, .bgra8Unorm)
    let grey = [UInt32](repeating: 0xffc8c8c8, count: 32 * 32)
    grey.withUnsafeBytes {
      camera.replace(region: MTLRegionMake2D(0, 0, 32, 32), mipmapLevel: 0,
        withBytes: $0.baseAddress!, bytesPerRow: 32 * 4)
    }
    let buffer = try triangle(device, fade: gradient ? 0 : 1, hint: hint, rightFade: 1)
    let command = try #require(queue.makeCommandBuffer())
    renderer.render(to: target, command: command, buffers: [buffer], projectionView: matrix,
      camera: camera, time: time, reduceMotion: reduceMotion)
    await finish(command)
    return pixels(target)
  }

  private let redCore = SIMD4<UInt16>(232, 37, 26, 255)
  private let whiteEdge = SIMD4<UInt16>(219, 219, 219, 255)
  private let dimmed = SIMD4<UInt16>(110, 110, 110, 255)

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func unobservedStripesDimGapsAndHaveWhiteEdgesWithoutMotion() async throws {
    let image = try await overlay(.diagonal)
    #expect(image[5 * 32 + 5] == redCore)
    #expect(image[7 * 32 + 7] == whiteEdge)
    #expect(image[11 * 32 + 10] == dimmed)
    let later = try await overlay(.diagonal, time: 0.25)
    #expect(image == later)
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func coverageBoundaryIsTwoSolidRedPixels() async throws {
    // The oversized triangle interpolates need = x / 64. The 1/8 threshold is x = 8.
    let image = try await overlay(.diagonal, gradient: true)
    for y in 0..<32 {
      let row = y * 32
      #expect(image[row + 7] == redCore && image[row + 8] == redCore)
      #expect(image[row + 6] != redCore && image[row + 9] != redCore)
    }
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func farSurfaceDrawsOutlinedDots() async throws {
    let image = try await overlay(.closer)
    #expect(image[7 * 32 + 7] == redCore)
    #expect(image[7 * 32 + 11] == whiteEdge && image[11 * 32 + 7] == whiteEdge)
    #expect(image[7 * 32 + 14] == dimmed && image[14 * 32 + 7] == dimmed)
    #expect(image[23 * 32 + 23] == redCore)
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func stripeCrawlFollowsTheCurrentProjectionAndStopsForReduceMotion() async throws {
    let right = MeshHint.move(SIMD3(1, 0, 0))
    let start = try await overlay(right)
    let later = try await overlay(right, time: 0.25)
    // White notches travel four drawable pixels to the right in a quarter second.
    let row = 7 * 32
    #expect(start[row] == whiteEdge && later[row] == redCore)
    #expect(start[row + 4] == redCore && later[row + 4] == whiteEdge)
    #expect(later[row + 28] == redCore)
    let rotated = simd_float4x4(columns: (SIMD4(0, 1, 0, 0), SIMD4(-1, 0, 0, 0),
      SIMD4(0, 0, 1, 0), SIMD4(0, 0, 0, 1)))
    let up = try await overlay(right, time: 0.25, matrix: rotated)
    #expect(up[28 * 32 + 7] == whiteEdge && up[4 * 32 + 7] == redCore)
    let still = try await overlay(right, time: 0.25, reduceMotion: true)
    #expect(still == start)
  }

  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func coveredFacesPreserveCameraAndHideRearStripes() async throws {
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
          let core = result[5 * 32 + 5], gap = result[11 * 32 + 10]
          #expect(core.x > original[0].x && core.y < original[0].y && core.z < original[0].z)
          #expect(gap.y < original[0].y && gap.z < original[0].z)
          #expect(result.allSatisfy { $0.w == original[0].w })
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
