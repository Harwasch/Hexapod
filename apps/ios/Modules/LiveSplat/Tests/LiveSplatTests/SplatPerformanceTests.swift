#if canImport(Metal) && !targetEnvironment(simulator)
  import Foundation
  @preconcurrency import Metal
  import Testing
  @testable import LiveSplat

  /// Hardware acceptance, opt in on a release build. Measure GPU timestamps
  /// separately so a fast CPU submission cannot hide a slow GPU.
  @Test(.enabled(if: ProcessInfo.processInfo.environment["SPLAT_METAL_PERF"] == "1"
    && MTLCreateSystemDefaultDevice() != nil))
  func millionPointSortFitsSixRefreshIntervals() throws {
    let n = 1_000_000
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let pass = try SplatRadix(device: device, capacity: n)
    let points = try #require(device.makeBuffer(length: n * 32, options: .storageModeShared))
    let order = try #require(device.makeBuffer(length: n * 4, options: .storageModeShared))
    let base = points.contents().bindMemory(to: PackedSplat.self, capacity: n)
    for i in 0..<n {
      base[i] = try testPoint(SIMD3(0, 0, Float((i * 7919) % n) / Float(n)))
    }
    var samples = [Double]()
    for _ in 0..<11 {
      let command = try #require(queue.makeCommandBuffer())
      try pass.encode(command, points: points, order: order, count: n, back: SIMD3(0,0,1))
      command.commit()
      command.waitUntilCompleted()
      try #require(command.status == .completed)
      samples.append(command.gpuEndTime - command.gpuStartTime)
    }
    let p90 = samples.dropFirst().sorted()[8]
    print("Metal 1M sort p90=\(p90)s")
    #expect(p90 > 0 && p90 <= 6 * SplatBudget.frame)
  }

  #if os(iOS)
    import simd

    @Test(.enabled(if: ProcessInfo.processInfo.environment["SPLAT_METAL_PERF"] == "1"
      && MTLCreateSystemDefaultDevice() != nil))
    func millionPointDrawFitsOneRefreshInterval() async throws {
      let device = try #require(MTLCreateSystemDefaultDevice())
      let queue = try #require(device.makeCommandQueue())
      let descriptor = MTLTextureDescriptor.texture2DDescriptor(
        pixelFormat: .bgra8Unorm, width: 1024, height: 1024, mipmapped: false)
      descriptor.usage = .renderTarget
      let target = try #require(device.makeTexture(descriptor: descriptor))
      let file = tempCache()
      defer { try? FileManager.default.removeItem(at: file) }
      let tree = try SplatTree.build(at: file) { emit in
        for i in 0..<1_000_000 {
          let x = Float(i % 1000) * 0.003 - 1.5
          let y = Float(i / 1000) * 0.003 - 1.5
          try emit(PackedSplat(SavedGaussian(position: SIMD4(x,y,-2,1), color: SIMD4(1,0,0,0.8),
            axisX: SIMD4(0.001,0,0,0), axisY: SIMD4(0,0.001,0,0), axisZ: SIMD4(0,0,0.001,0))))
        }
      }
      let renderer = try SavedSplatRenderer(tree: tree)
      let projection = simd_float4x4(columns: (
        SIMD4(1,0,0,0), SIMD4(0,1,0,0), SIMD4(0,0,-1.001,-1), SIMD4(0,0,-0.1,0)))
      let sorted: Double? = await withCheckedContinuation { c in
        renderer.update(view: matrix_identity_float4x4, projection: projection,
          size: SIMD2(1024,1024), opacity: 1) { c.resume(returning: $0) }
      }
      try #require(sorted != nil && renderer.drawCount == 1_000_000)
      var samples = [Double]()
      for _ in 0..<11 {
        let command = try #require(queue.makeCommandBuffer())
        renderer.render(to: target, command: command, clear: true)
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
          command.addCompletedHandler { _ in c.resume() }
          command.commit()
        }
        try #require(command.status == .completed)
        samples.append(command.gpuEndTime - command.gpuStartTime)
      }
      let p90 = samples.dropFirst().sorted()[8]
      print("Metal 1M draw p90=\(p90)s")
      #expect(p90 > 0 && p90 <= SplatBudget.frame)
    }
  #endif
#endif
