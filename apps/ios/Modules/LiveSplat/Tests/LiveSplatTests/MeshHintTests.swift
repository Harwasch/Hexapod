import Foundation
import Testing
@testable import LiveSplat

private let wall = SIMD3<Float>(0, 0, 1)

@Test func headOnComesBeforeTheNearestMissingRing() throws {
  var map = MeshCoverage()
  let right = SIMD3<Float>(0.8, 0.2, 1)
  map.observe(point: .zero, normal: wall, camera: right, time: 0, blurPixels: 0)
  let move = try #require(map.hint(at: .zero, camera: right).direction)
  #expect(move.x < 0 && move.y < 0 && move.z > 0)
  // The target on the normal is one camera radius from the patch.
  let target = wall * sqrt(meshDot(right, right)) - right
  #expect(meshDot(move, target) > 0.99 * sqrt(meshDot(target, target)))
  map.observe(point: .zero, normal: wall, camera: wall, time: 1, blurPixels: 0)
  // Sector 1 (upper right) is full. A camera just above horizontal is
  // closer to sector 6 (lower right) than to sector 2 (top).
  let next = try #require(map.hint(at: .zero, camera: SIMD3(0.2, 0.02, 1)).direction)
  #expect(next.x > 0 && next.y < 0)
}

@Test func wallChoosesTheNearestUnfilledSideFromTheCurrentCamera() throws {
  var map = MeshCoverage()
  for (i, ray) in [wall, SIMD3(0.8, 0.2, 1), SIMD3(0.8, -0.2, 1)].enumerated() {
    map.observe(point: .zero, normal: wall, camera: ray, time: Double(i), blurPixels: 0)
  }
  for sign: Float in [-1, 1] {
    let camera = SIMD3<Float>(-0.2, 0.1 * sign, 1)
    let move = try #require(map.hint(at: .zero, camera: camera).direction)
    #expect(move.x < 0 && move.y * sign > 0)
  }
  map.observe(point: .zero, normal: wall, camera: SIMD3(-0.8, 0.2, 1), time: 3, blurPixels: 0)
  #expect(map.hint(at: .zero, camera: wall) == .none)
}

@Test func tabletopFromStandingGuidesUpAndInUntilOverhead() throws {
  var map = MeshCoverage()
  let up = SIMD3<Float>(0, 1, 0)
  let front = SIMD3<Float>(0, 0.65, 0.8)
  for (i, ray) in [front, SIMD3(0.8, 0.65, 0), SIMD3(-0.8, 0.65, 0)].enumerated() {
    map.observe(point: .zero, normal: up, camera: ray, time: Double(i), blurPixels: 0)
    let move = try #require(map.hint(at: .zero, camera: front).direction)
    #expect(move.y > 0 && move.z < 0 && move.x == 0)
  }
  map.observe(point: .zero, normal: up, camera: up, time: 3, blurPixels: 0)
  #expect(map.hint(at: .zero, camera: up) == .none)
}

@Test func onlySharpUsefulRaysBlockedByDistanceRequestDots() {
  var map = MeshCoverage()
  func sample(_ ray: SIMD3<Float>, time: Double, blur: Float = 0) -> MeshHint {
    map.observe(point: .zero, normal: wall, camera: ray, time: time, blurPixels: blur)
    return map.hint(at: .zero, camera: ray, visibleNormal: wall, blurPixels: blur)
  }
  #expect(map.hint(at: .zero, camera: wall) == .diagonal)
  #expect(sample(wall * 3, time: 0) == .closer)
  #expect(map.cells.isEmpty)
  #expect(sample(wall * 2.25, time: 1, blur: 3) == .diagonal)
  #expect(sample(SIMD3(2.2, 0, 0.2), time: 2) == .diagonal)
  #expect(sample(wall * 2.25, time: 3) == .closer)
  #expect(sample(wall * 2, time: 4).direction != nil)
  #expect(sample(wall * 2.25, time: 5).direction != nil)
  #expect(sample(SIMD3(1.6, 0, 1.6), time: 6) == .closer)
  #expect(sample(SIMD3(1.6, 0, 1.6), time: 7, blur: 4).direction != nil)
}

@Test func temporalBlendTurnsGraduallyAndResetsForNewModes() throws {
  let right = MeshHint.move(SIMD3(1, 0, 0))
  let up = MeshHint.move(SIMD3(0, 1, 0))
  let first = up.smoothed(from: right, blend: 0.25)
  let a = try #require(first.direction)
  let b = try #require(up.smoothed(from: first, blend: 0.25).direction)
  #expect(a.x > a.y && a.y > 0 && b.y > a.y)
  #expect(abs(meshDot(a, a) - 1) < 4 * Float.ulpOfOne)
  #expect(up.smoothed(from: .closer, blend: 0.25) == up)
  #expect(MeshHint.none.smoothed(from: up, blend: 0.25) == .none)
  #expect(up.smoothed(from: .move(SIMD3(0, -1, 0)), blend: 0.5) == up)
}

@Test func scanVertexAddsOnlyFourBytesAndBlendsOnlyMatchingCells() {
  #expect(MemoryLayout<ScanVertex>.stride == 20)
  #expect(MemoryLayout<ScanVertex>.offset(of: \.hint) == 16)
  let rule = MeshCoverageRule()
  let old = ScanVertex(.zero, fade: 0.75, hint: .move(SIMD3(-1, 0, 0)))
  #expect(old.hint == SIMD4(-127, 0, 0, 0))
  let dots = ScanVertex(.zero, fade: 1, hint: .closer)
  #expect(dots.hint == SIMD4(0, 0, 0, 1))
  let blend = rule.hintBlend(elapsed: 1.0 / 12)
  #expect(blend > 0 && blend < 0.5 && rule.hintBlend(elapsed: 1) > blend)
  let up = MeshHint.move(SIMD3(0, 1, 0))
  let next = ScanVertex(.zero, fade: 0.5, hint: up, previous: old, blend: blend, rule: rule)
  #expect(next.hint.x < 0 && next.hint.y > 0)
  let changed = ScanVertex(wall, fade: 0.5, hint: up, previous: old, blend: blend, rule: rule)
  #expect(changed.hint == SIMD4(0, 127, 0, 0))
  #expect(ScanVertex(.zero, fade: 0, hint: up).hint == .zero)
}
