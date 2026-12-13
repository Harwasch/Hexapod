#if canImport(Metal)
  import Foundation
  @preconcurrency import Metal
  import Testing
  @testable import LiveSplat

  @Test(.enabled(if: MTLCreateSystemDefaultDevice() != nil, "Requires Metal"))
  func metalDepthIsStableForTiesAcrossGroupsAndPrefixTiles() throws {
    let n = 256 * 257 + 7
    let device = try #require(MTLCreateSystemDefaultDevice())
    let pass = try SplatRadix(device: device, capacity: n)
    let points = try #require(device.makeBuffer(length: n * 32, options: .storageModeShared))
    let order = try #require(device.makeBuffer(length: n * 4, options: .storageModeShared))
    let depths: [Float] = [-2, 0, -1, -0.0, 3.25, -2, 1, -100, 1.125]
    for i in 0..<n {
      let p = try testPoint(SIMD3(1,0,depths[i % depths.count]))
      points.contents().storeBytes(of: p, toByteOffset: i * 32, as: PackedSplat.self)
    }
    for sign: Float in [-1,1] {
      let command = try #require(device.makeCommandQueue()?.makeCommandBuffer())
      try pass.encode(command, points: points, order: order, count: n, back: SIMD3(0,0,sign))
      command.commit()
      command.waitUntilCompleted()
      #expect(command.status == .completed)
      let expected = (0..<n).sorted { sign * depths[$0 % depths.count] < sign * depths[$1 % depths.count] }
      let actual = order.contents().assumingMemoryBound(to: UInt32.self)
      #expect(expected.indices.allSatisfy { actual[$0] == UInt32(expected[$0]) })
    }
  }
#endif

#if os(Linux)
  import Foundation
  import Testing

  @Test func savedDepthPassStaysOnMetalAndUsesFullKeys() throws {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Sources/LiveSplat")
    let pass = try String(contentsOf: root.appendingPathComponent("SplatRadix.swift"), encoding: .utf8)
    let shader = try String(contentsOf: root.appendingPathComponent("Shaders/SavedSplat.metal"), encoding: .utf8)
    for stage in ["splatDepth", "splatHistogram", "splatPrefix", "splatScatter"] {
      #expect(pass.contains(stage) && shader.contains("kernel void " + stage))
    }
    #expect(!pass.contains("waitUntilCompleted"))
    #expect(shader.contains("simd_prefix_exclusive_sum"))
    #expect(shader.contains("as_type<uint>"))
  }
#endif
