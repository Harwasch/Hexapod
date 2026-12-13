#if canImport(RealityKit) && os(iOS)
  @preconcurrency import Metal
  import Testing
  import simd
  @testable import LiveSplat

  /// Magnify one voxel over the target. Keep the original geometry through all three views.
  @Test(.enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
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
    for (frame, x) in [Float(0), 0.3, -0.3].enumerated() {
      coverage.observe(point: .zero, normal: SIMD3(0, 0, 1), camera: SIMD3(x, 0, 1),
        time: Double(frame), blurPixels: 0)
      buffer.refreshFade(from: coverage)
      let command = try #require(queue.makeCommandBuffer())
      renderer.render(to: target, command: command, buffers: [buffer],
        projectionView: matrix, camera: camera)
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        command.addCompletedHandler { _ in continuation.resume() }
        command.commit()
      }
      #expect(command.status == .completed)
      reds.append(redExcess(3, 3))
      #expect(redExcess(10, 10) == reds[frame])
      #expect(redExcess(6, 7) == 0)
    }
    // A full line adds half the red-green difference (232 - 37), rounded to bytes.
    #expect((97...98).contains(reds[0]))
    #expect(reds[0] > reds[1] && reds[1] > 0 && reds[2] == 0)
  }
#endif
