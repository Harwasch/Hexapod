import Foundation
import Testing
@testable import LiveSplat

@Test func meshRuleFadesOnlyWhenBothScoresImprove() {
  let rule = MeshCoverageRule()
  #expect(rule.voxel == 0.05)
  #expect(rule.stripeStyle == SIMD4(2, 10, 0.5, 0))
  #expect(rule.key(SIMD3(-0.001, 0.049, 0.05)) == SIMD3(-1, 0, 1))
  #expect(rule.weight(distance: 1.5, cosine: 0.5) == 1)
  #expect(rule.weight(distance: 2, cosine: 1) == 0.5)
  #expect(rule.weight(distance: 2.5, cosine: 1) == 0)
  #expect(rule.weight(distance: 3, cosine: 1) == 0)
  #expect(rule.weight(distance: 1, cosine: 0.49) == 0)
  #expect(rule.opacity(weightedViews: 100, spreadDegrees: 0) == 1)
  #expect(rule.opacity(weightedViews: 3, spreadDegrees: 12.5) == 0.5)
  #expect(rule.opacity(weightedViews: 0.75, spreadDegrees: 25) == 0.75)
  #expect(rule.opacity(weightedViews: 3, spreadDegrees: 25) == 0)
  #expect(rule.opacity(weightedViews: 10, spreadDegrees: 90) == 0)
}

@Test func meshCoverageRequiresThreeDistinctViewsEvenAfterHoldingStill() throws {
  var map = MeshCoverage()
  func sample(_ frame: Int, degrees: Double) -> Float {
    let radians = degrees * .pi / 180
    let camera = SIMD3<Float>(Float(sin(radians)), 0, Float(cos(radians)))
    return map.observe(point: .zero, normal: SIMD3(0, 0, 1), camera: camera,
      time: Double(frame) / 12, blurPixels: 0)
  }

  for frame in 0..<120 {
    #expect(sample(frame, degrees: 0) == 1)
  }
  #expect(map.cells[.zero]?.weightedViews == 1)
  let partial = sample(120, degrees: 30)
  #expect(partial > 0 && partial < 1)
  // Near the first direction, even though far from the most recent one.
  let spread = map.cells[.zero]?.spreadDegrees
  #expect(sample(121, degrees: -4) == partial)
  #expect(map.cells[.zero]?.spreadDegrees == spread)
  #expect(map.cells[.zero]?.weightedViews == 2)
  #expect(sample(122, degrees: 5) == 0)
  let cell = try #require(map.cells[.zero])
  #expect(cell.weightedViews == 3 && cell.spreadDegrees >= 25)
}

@Test func meshRemeshingSeamsSharpnessAndPairwiseSpread() throws {
  var map = MeshCoverage()
  let n = SIMD3<Float>(0, 0, 1)
  func sample(_ t: Double, _ ray: SIMD3<Float>, _ blur: Float = 0,
    point: SIMD3<Float> = .zero) -> Float {
    map.observe(point: point, normal: n, camera: point + ray, time: t, blurPixels: blur)
  }
  #expect(sample(0, n, 3) == 1)
  #expect(sample(1, n, .nan) == 1)
  #expect(sample(2, -n) == 1)
  #expect(sample(3, n * 2, 2.9) == 1)
  #expect(sample(3, n, point: SIMD3(0.01, 0, 0)) == 1)
  #expect(map.cells.count == 1)
  #expect(map.cells[.zero]?.weightedViews == 0.5)
  #expect(sample(4, n) == 1)
  #expect(map.cells[.zero]?.weightedViews == 0.5)
  let partial = sample(5, SIMD3(0, 0.3, 1))
  let faded = sample(6, SIMD3(0, -0.3, 1))
  #expect(faded > 0 && faded < partial)
  let cell = try #require(map.cells[.zero])
  #expect(cell.weightedViews == 2.5 && cell.spreadDegrees > 30)
  #expect(cell.centre == SIMD3(repeating: 0.025) && cell.normal == n)
  #expect(sample(7, SIMD3(0.3, 0, 1)) == 0)
}

@Test func meshCoverageStoragePlateaus() {
  var rule = MeshCoverageRule()
  rule.capacity = 100
  rule.directionLimit = 4
  rule.minimumViewSeparation = 10
  var map = MeshCoverage(rule: rule)
  for frame in 0..<300 {
    // Accept 0, 12, 24, 36 and 48 degrees, then hold still with a full history.
    let radians = Double(min(frame, 8) * 6) * .pi / 180
    let ray = SIMD3<Float>(Float(sin(radians)), 0, Float(cos(radians)))
    for i in 0..<128 {
      let p = SIMD3(Float(i) / 10, 0, 0)
      let n = SIMD3<Float>(0, 0, 1)
      map.observe(point: p, normal: n, camera: p + ray, time: Double(frame), blurPixels: 0)
    }
  }
  #expect(map.cells.count == 100)
  #expect(map.cells[.zero]?.weightedViews == 5)
}

@Test func fullCoverageMapCanFollowTheScanIntoAnotherRoom() {
  var rule = MeshCoverageRule()
  rule.capacity = 2
  var map = MeshCoverage(rule: rule)
  func sample(_ x: Float, _ time: Double) {
    map.observe(point: SIMD3(x, 0, 0), normal: SIMD3(0, 0, 1),
      camera: SIMD3(x, 0, 1), time: time, blurPixels: 0)
  }
  sample(0, 0)
  sample(1, 1)
  sample(0, 60)
  sample(2, 60)
  sample(2, 61)
  #expect(map.cells.count == 2)
  #expect(map.cells[.zero] != nil)
  #expect(map.cells[rule.key(SIMD3(2, 0, 0))]?.weightedViews == 1)
}

@Test func cachedSeamUsesTheNewestFadeWithoutChangingAnInflightDraw() {
  var coverage = MeshCoverage()
  let point = SIMD3<Float>(0.01, 0.01, 0.01)
  let normal = SIMD3<Float>(0, 0, 1)
  let opacity = coverage.observe(point: point, normal: normal, camera: point + normal,
    time: 1, blurPixels: 0)
  let previous = [SIMD4(point, opacity)]
  let initialRevision = coverage.fadeRevision
  // Only the other anchor sharing this cell gets the next two turns.
  for x: Float in [-0.3, 0.3] {
    coverage.observe(point: point + SIMD3(0.001, 0, 0), normal: normal,
      camera: point + SIMD3(x, 0, 1), time: Double(x) + 2, blurPixels: 0)
  }
  #expect(coverage.opacity(at: point) == 0)
  #expect(coverage.fadeRevision != initialRevision)
  let cached = previous.withUnsafeBufferPointer(coverage.refreshedVertices) ?? previous
  #expect(cached.withUnsafeBufferPointer(coverage.refreshedVertices) == nil)
  #expect(previous[0].w == 1)
  #expect(cached[0].w == 0)
}

@Test func scanShaderPreservesCameraAndUsesDrawablePixelCentres() throws {
  let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Sources/LiveSplat")
  let shader = try String(contentsOf: root.appendingPathComponent("Shaders/ScanMesh.metal"), encoding: .utf8)
  let renderer = try String(contentsOf: root.appendingPathComponent("ScanMeshRenderer.swift"), encoding: .utf8)
  // Linux cannot link Metal. Guard the CPU/MSL contract in addition to the Apple pixel tests.
  #expect(MemoryLayout<SIMD4<Float>>.stride == 16)
  #expect(shader.contains("device const float4 *vertices"))
  #expect(shader.contains("v.xyz, v.w"))
  #expect(shader.contains("in.position.xy / targetSize"))
  #expect(!shader.contains("mix(background, grey"))
  #expect(!renderer.contains("target.pixelFormat == .rgba16Float ? hdr : standard"))
}

@Test func packedWallVerticesCarryFractionalThenZeroFadeInFourthFloat() throws {
  let points: [SIMD3<Float>] = [SIMD3(0, 0, -1.2), SIMD3(0.1, 0, -1.2), SIMD3(0, 0.1, -1.2)]
  let mesh = ScanMesh(vertices: points)
  var map = MeshCoverage()
  for (frame, x) in [Float(-0.35), 0, 0.35].enumerated() {
    let opacity = points.map {
      map.observe(point: $0, normal: SIMD3(0, 0, 1), camera: SIMD3(x, 0, 0),
        time: Double(frame), blurPixels: 2)
    }
    let packed = try #require(mesh.packedVertices(opacity: opacity))
    let floats = packed.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
    #expect(floats.count == 12)
    for (i, point) in points.enumerated() {
      let offset = i * 4
      #expect(Array(floats[offset..<(offset + 3)]) == [point.x, point.y, point.z])
      let fade = floats[offset + 3]
      switch frame {
      case 0: #expect(fade == 1)
      case 1: #expect(fade > 0 && fade < 1)
      default: #expect(fade == 0)
      }
    }
  }
}
