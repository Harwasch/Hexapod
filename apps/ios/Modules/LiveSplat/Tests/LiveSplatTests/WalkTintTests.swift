import Foundation
import Testing
@testable import LiveSplat

private typealias Point = SIMD3<Float>

private extension ScanCoverage {
  mutating func visit(_ t: Double, _ x: Float = 0, z: Float = 1, point: Point = .zero,
    normal: Point = [0,0,1], blur: Float = 1, interior: Bool = true)
  {
    observe(point: point, normal: normal, camera: [x, 0, z], time: t, blurPixels: blur, interior: interior)
  }

  func pending(_ p: Point = .zero) -> Bool {
    let k = Self.key(p)
    guard let i = slots.firstIndex(where: { $0.w != 0 && Key($0.x, $0.y, $0.z) == k }) else { return false }
    return pendingTint[i / 32] & (1 << (i % 32)) != 0
  }
}

@Suite struct WalkTintTests {
  @Test func turningAndMovingAlongTheRayDoNotCountAsTwoPositions() {
    var map = ScanCoverage()
    for i in 0...24 {
      // Different pixels of the same cell and changing normals, fixed centre.
      map.visit(Double(i) / 8, point: [i.isMultiple(of: 2) ? 0 : 0.09, 0, 0],
        normal: [sin(Float(i)), 0, 1])
    }
    map.visit(4, z: 2)
    #expect(map.fraction == 1 && map.pending())
    #expect(map.tintClearedCount == 0)
    #expect(map.revision == 1)
  }

  @Test func sidewaysStepUsesFirstGoodRayAndRequiresAnotherGoodLook() {
    var map = ScanCoverage()
    map.visit(0, -0.4, z: 3, blur: 4)
    for i in 1...5 { map.visit(Double(i) / 8, z: 3) }
    let slots = map.slots
    let revision = map.revision
    for blur: Float in [4, .nan, -.infinity] { map.visit(1, 1, z: 3, blur: blur) }
    map.visit(1, 1, z: 3, interior: false)
    map.visit(1, 1, z: 3, normal: [0,1,0])
    map.visit(1, 1, z: 5)
    map.visit(1, 0.1874, z: 2)
    map.visit(1, 0.4, z: 2)
    #expect(map.pending() && map.revision == revision)
    map.visit(1.125, 0.1875, z: 2)
    #expect(!map.pending() && map.revision == revision + 1)
    #expect(map.tintClearedCount == 1 && map.leanCount == 0)
    #expect(map.slots == slots)
    map.visit(30, z: 3)
    #expect(!map.pending() && map.revision == revision + 1)
  }

  @Test func diagonalRayUsesPerpendicularDistance() {
    var map = ScanCoverage()
    for i in 0...4 { map.visit(Double(i) / 8, 1) }
    map.visit(1, 2, z: 2)
    map.visit(2, 1.07)
    #expect(map.pending())
    map.visit(3, 1.09)
    #expect(!map.pending())
  }

  @Test func leanNeedsGoodTimeAndProximityAndDoesNotCreditGaps() {
    var map = ScanCoverage()
    for i in 0...4 { map.visit(Double(i) / 8) }
    // A missing previous pose after tracking loss makes reprojection unavailable.
    map.visit(60, 0.03, blur: .infinity)
    for i in 1...3 {
      for _ in 0..<20 { map.visit(60 + Double(i) / 8, 0.03) }
    }
    #expect(map.pending())
    map.visit(61, 0.029)
    map.visit(62, 0.03, z: 1.21)
    #expect(map.pending())
    map.visit(63, 0.03)
    #expect(!map.pending() && map.leanCount == 1)
    map.visit(64, 0.3)
    #expect(map.tintClearedCount == 1 && map.leanCount == 1)
  }

  @Test func stalledFramesCannotEarnASecondOfDwell() {
    var map = ScanCoverage()
    for i in 0...7 { map.visit(Double(i * 30), i == 0 ? 0 : 0.04) }
    #expect(map.pending())
    map.visit(240, 0.04)
    #expect(map.leanCount == 1)
  }

  @Test func floorAndFarCapAreInclusiveAndDoNotExtendColourRange() {
    for (distance, step): (Float, Float) in [(1, 0.06), (4.5, 0.30)] {
      var map = ScanCoverage()
      for i in 0...3 { map.visit(Double(i) / 8, z: distance) }
      map.visit(0.5, step.nextDown, z: distance - 0.02)
      #expect(map.pending())
      map.visit(0.625, step, z: distance - 0.02)
      #expect(!map.pending() && map.leanCount == 0)
    }
    var far = ScanCoverage()
    for i in 0...16 { far.visit(Double(i) / 8, Float(i) / 16, z: 4.51) }
    #expect(far.seenCount == 1 && far.revision == 0)
  }

  @Test func movingBeforeColourNeverFlashesTint() {
    var map = ScanCoverage()
    map.visit(0)
    map.visit(0.125, 0.1)
    #expect(map.revision == 0 && map.clearedCount == 0)
    map.visit(0.25)
    _ = map.publish(at: 0.25) { _ in true }
    #expect(map.fraction == 1 && !map.pending())
    #expect(map.tintClearedCount == 1 && map.tintFades.allSatisfy { $0.w == 0 })
    #expect(map.opacity(at: .zero, time: 0.375) == 0.5)
  }

  @Test func rehashDuringTintFadeDoesNotRestartIt() {
    var map = ScanCoverage()
    for j in 0...2 { map.visit(Double(j) / 8) }
    _ = map.publish(at: 0.25) { _ in true }
    map.visit(0.5, 0.1)
    _ = map.publish(at: 0.5) { _ in true }
    let fading = map.tintFades
    for time in [0.5, 0.625] {
      for i in 1...8 { map.visit(time, Float(i), point: [Float(i),0,0]) }
    }
    _ = map.publish(at: 0.625) { _ in true }
    #expect(map.slots.count == 32 && !map.pending() && map.tintFades == fading)
    let start = Float(bitPattern: UInt32(bitPattern: fading[0].w))
    #expect(CoverageAppearance.opacity(age: 0.625 - start) == 0.5)
    #expect(CoverageAppearance.opacity(age: 0.75 - start) == 0)
  }

  @Test func collisionsAndGrowthKeepBitsAndFadeTimesAttachedToWorldKeys() {
    var map = ScanCoverage()
    for i in 0..<400 {
      let x = Float(i) * 1.6
      let p = Point(x, 0, 0)
      let t = 1000000 + Double(i)
      for j in 0...3 { map.visit(t + Double(j) / 8, x, point: p) }
      _ = map.publish(at: t + 0.375) { _ in true }
      if i.isMultiple(of: 3) { map.visit(t + 0.5, x + 0.1, point: p) }
      _ = map.publish(at: t + 0.625) { _ in true }
    }
    #expect(map.pendingTint.count * 32 == map.slots.count)
    #expect(map.tintClearedCount == 134)
    #expect((0..<400).allSatisfy { map.pending([Float($0) * 1.6, 0, 0]) == !$0.isMultiple(of: 3) })
    let fades = map.tintFades.filter { $0.w != 0 }
    #expect(fades.count == 1)
    #expect(fades.first?.x == ScanCoverage.key([Float(399) * 1.6,0,0]).x)
    #expect(fades.first?.w == Int32(bitPattern: Float(399.625).bitPattern))
  }

  @Test func nonFiniteOrOutOfOrderLooksCannotMoveTheFirstCameraOrClear() {
    var map = ScanCoverage()
    map.visit(.nan, 1)
    map.visit(0, .infinity)
    map.visit(0, point: [.nan,0,0])
    #expect(map.seenCount == 0)
    map.visit(0, 0.5, normal: [.infinity,0,1])
    map.visit(0, 0.5, blur: .nan)
    for i in 1...6 { map.visit(Double(i) / 8) }
    map.visit(0.1, 0.5)
    map.visit(.infinity, 0.5)
    map.visit(1, .nan)
    map.visit(1, 0.5, normal: [.nan,0,1])
    #expect(map.pending() && map.revision == 1)
    map.visit(1, 0.5)
    #expect(!map.pending())
  }

  @Test func onlyRevealedColourGetsACoolWashWhichFadesToTheOriginal() {
    let camera = Point(repeating: 0.5)
    let grey = CoverageAppearance.colour(camera, opacity: 1)
    #expect(CoverageAppearance.colour(camera, opacity: 1, tint: 1) == grey)
    let tinted = CoverageAppearance.colour(camera, opacity: 0, tint: 1)
    #expect(tinted == Point(0.425, 0.5, 0.575))
    let half = CoverageAppearance.opacity(age: 0.125)
    #expect(CoverageAppearance.colour(camera, opacity: 0, tint: half) == (tinted + camera) / 2)
    #expect(CoverageAppearance.colour(camera, opacity: 0, tint: CoverageAppearance.opacity(age: 0.25)) == camera)
    #expect(CoverageAppearance.colour([1,0,0], opacity: 0, tint: 1) == [1,0,0])
  }
}

@Test func bothPreviewsReadTheSharedTintAndTheWorkerPublishesIt() throws {
  let package = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
  func source(_ name: String) throws -> String {
    try String(contentsOf: package.appendingPathComponent("Sources/LiveSplat/" + name), encoding: .utf8)
  }
  let pass = try source("CoverageMetalPass.swift")
  #expect(MemoryLayout<TintUniforms>.stride == 8)
  #expect(MemoryLayout<TintUniforms>.offset(of: \.wash) == 4)
  #expect(pass.contains(".rg16Float"))
  #expect(pass.contains("map.pendingTint") && pass.contains("map.tintFades"))
  #expect(pass.contains("CoverageAppearance.wash"))
  let shader = try source("Shaders/ScanMesh.metal")
  #expect(shader.contains("struct TintUniforms { uint mask; float wash; };"))
  #expect(shader.contains("pending[slot / 32]") && shader.contains("slot % 32"))
  #expect(shader.contains("scanOpacity(point, recent, fades, slot, 0)"))
  #expect(shader.contains("tint.wash * wash * (1 - need.x)"))
  #expect(shader.contains("mask.sample(sensor, xy).rg"))
  #expect(try source("Shaders/LiveSplat.metal").contains("mask.sample(linear, uv).rg"))
  let veil = try source("Shaders/ScanRGB.h")
  #expect(veil.contains("float2 need"))
  // The wash is mixed in display space on both kinds of target.
  #expect(veil.contains("linear ? scanLinear(scanEncoded(base) + cool) : base + cool"))
  #expect(try source("Shaders/LiveSplat.metal").contains("need, luma, isLinear != 0"))
  #expect(try source("MetalPreview.swift").contains("holdsLinearColour"))
  let app = package.deletingLastPathComponent().deletingLastPathComponent()
  let worker = try String(contentsOf: app.appendingPathComponent("App/MeshScan.swift"), encoding: .utf8)
  #expect(worker.contains("coverage.publish(at:"))
}

@Test func tintOnlyUpdatesWaitAtMostOneFadeAndStartFadingWhenPublished() {
  var map = ScanCoverage()
  for j in 0...2 {
    for x: Float in [0, 1] {
      map.visit(Double(j) / 8, x, point: [x,0,0])
    }
  }
  #expect(map.publish(at: 0.25) { $0.clearedCount } == 2)
  map.visit(0.3125, 0.1)
  #expect(map.publish(at: 0.3125) { _ in true } == nil)
  map.visit(0.375, 1.1, point: [1,0,0])
  #expect(map.publish(at: 0.375) { _ in true } == nil)
  // Even after a failed buffer allocation, publish both changes on retry.
  #expect(map.publish(at: 0.5) { _ in nil as Bool? } == nil)
  let table: [SIMD4<Int32>]? = map.publish(at: 0.625) { $0.tintFades }
  let changes = (table ?? []).filter { $0.w != 0 }
  #expect(changes.count == 2)
  #expect(changes.allSatisfy { $0.w == Int32(bitPattern: Float(0.625).bitPattern) })
  #expect(map.publish(at: 1) { _ in true } == nil)
}

@Test func colourNeverWaitsForATintBatch() {
  var map = ScanCoverage()
  for j in 0...3 {
    let t = Double(j) / 8
    map.visit(t, j == 3 ? 0.1 : 0)
    if j >= 2 { map.visit(t, 1, point: [1,0,0]) }
    if j == 2 { #expect(map.publish(at: t) { $0.clearedCount } == 1) }
    if j == 3 { #expect(map.publish(at: t) { $0.clearedCount } == 2) }
  }
  #expect(map.tintFades.contains { $0.w == Int32(bitPattern: Float(0.375).bitPattern) })
}
