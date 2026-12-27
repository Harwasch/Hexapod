#if canImport(RealityKit) && os(iOS)
  import Foundation
  @preconcurrency import Metal
  import Testing
  import simd
  @testable import LiveSplat

  /// Read back a real fragment before and after clipping, reusing the same
  /// order buffer. The Gaussian and classified wall both lie at z = -1.
  @Test(.tags(.appleOnly), .enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"), arguments: [false, true])
  func savedGaussianIsRemovedByTheActiveWallOnly(merged: Bool) async throws {
    let device = try #require(MTLCreateSystemDefaultDevice())
    let queue = try #require(device.makeCommandQueue())
    let descriptor = MTLTextureDescriptor.texture2DDescriptor(
      pixelFormat: .bgra8Unorm, width: 64, height: 64, mipmapped: false)
    descriptor.usage = .renderTarget
    descriptor.storageMode = .shared
    let target = try #require(device.makeTexture(descriptor: descriptor))
    let g = try Gaussian(
      position: SplatVector(0, 0, -1), scale: SplatVector(0.1, 0.1, 0.1),
      opacity: 0.9, color: SplatVector(1, 0, 0))
    let file = tempCache()
    defer { try? FileManager.default.removeItem(at: file) }
    let saved = try SavedSplat(data: SplatPLY.encode([g]))
    let renderer: SavedSplatRenderer
    if merged {
      let tree = try SplatTree.build(at: file, leafSize: 1) { emit in
        for _ in 0..<2 { try emit(PackedSplat(saved.gaussians[0])) }
      }
      renderer = try SavedSplatRenderer(tree: tree, training: [], availableMemory: rendererTestMemory)
    } else {
      renderer = try SavedSplatRenderer(tree: nil, training: saved.gaussians, availableMemory: rendererTestMemory)
    }
    let projection = simd_float4x4(
      columns: (
        SIMD4(1, 0, 0, 0), SIMD4(0, 1, 0, 0), SIMD4(0, 0, -1.001, -1), SIMD4(0, 0, -0.1, 0)
      ))
    let duration: Double? = await withCheckedContinuation { continuation in
      renderer.update(view: matrix_identity_float4x4, projection: projection,
        size: SIMD2(64, 64), opacity: 1) { continuation.resume(returning: $0) }
    }
    #expect(duration != nil && renderer.drawCount == 1)
    let mesh = ScanMesh(
      vertices: [SIMD3(-1, -1, -1), SIMD3(1, -1, -1), SIMD3(0, 1, -1)],
      faces: [.init(SIMD3(0, 1, 2), classification: 1)])
    let room = RoomCutaway(mesh: mesh)
    for enabled in [false, true] {
      let cuts = room.active(eye: SIMD3(0, 0, -2), enabled: enabled)
      let command = try #require(queue.makeCommandBuffer())
      renderer.render(to: target, command: command, clear: true, cuts: cuts)
      await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
        command.addCompletedHandler { _ in continuation.resume() }
        command.commit()
      }
      #expect(command.status == .completed)
      var bgra = SIMD4<UInt8>.zero
      target.getBytes(&bgra, bytesPerRow: 4, from: MTLRegionMake2D(32, 32, 1, 1), mipmapLevel: 0)
      #expect((bgra.z > 128) == !enabled)
    }
  }
#endif
