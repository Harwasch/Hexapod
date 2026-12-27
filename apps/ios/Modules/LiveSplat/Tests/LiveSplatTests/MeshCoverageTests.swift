import Foundation
import Testing
@testable import LiveSplat

@Test func meshRuleRetainsDistanceIncidenceAndStyle() {
  let rule = MeshCoverageRule()
  #expect(rule.voxel == 0.05)
  #expect(rule.stripeStyle == SIMD4(4, 16, 1, 0.55))
  #expect(rule.edgeStyle == SIMD4(1.5, 0.75, 2, 0.125))
  #expect(rule.crawlOffset(time: 1000000.25, reduceMotion: false) == 4)
  #expect(rule.crawlOffset(time: 1000000.25, reduceMotion: true) == 0)
  #expect(rule.key(SIMD3(-0.001, 0.049, 0.05)) == SIMD3(-1, 0, 1))
  #expect(rule.weight(distance: 1.5, cosine: 0.5) == 1)
  #expect(rule.weight(distance: 2, cosine: 1) == 0.5)
  #expect(rule.weight(distance: 2.5, cosine: 1) == 0)
  #expect(rule.weight(distance: 3, cosine: 1) == 0)
  #expect(rule.weight(distance: 1, cosine: 0.49) == 0)
}

@Test func meshBinsRequireCentreAndThreeSectors() {
  let rule = MeshCoverageRule()
  #expect(rule.opacity(filledBins: 0) == 1)
  #expect(rule.opacity(filledBins: 1) == 0.75)
  #expect(rule.opacity(filledBins: 0b1111110) == 0.25)
  #expect(rule.opacity(filledBins: 0b1111) == 0)
  #expect(rule.opacity(filledBins: 0b1111111) == 0)
  var map = MeshCoverage()
  let n = SIMD3<Float>(0, 0, 1)
  func sample(_ angle: Double, time: Double) -> Float {
    let radians = angle * .pi / 180
    return map.observe(point: .zero, normal: n,
      camera: SIMD3(Float(sin(radians)), 0, Float(cos(radians))), time: time, blurPixels: 0)
  }
  #expect(sample(61, time: 0) == 1)
  #expect(sample(24, time: 1) == 0.75)
  #expect(sample(-24, time: 2) == 0.75)
  #expect(sample(26, time: 3) == 0.5)
  #expect(sample(55, time: 4) == 0.5)
  #expect(sample(-35, time: 5) == 0.25)
  #expect(map.observe(point: .zero, normal: n, camera: SIMD3(0, 0.8, 1),
    time: 6, blurPixels: 0) == 0)
}

@Test func meshRetainsStrongestSharpWeightPerBinAcrossSeams() throws {
  var map = MeshCoverage()
  let n = SIMD3<Float>(0, 0, 1)
  func sample(_ t: Double, _ ray: SIMD3<Float>, _ blur: Float = 0,
    point: SIMD3<Float> = .zero) -> Float {
    map.observe(point: point, normal: n, camera: point + ray, time: t, blurPixels: blur)
  }
  #expect(sample(0, n, 3) == 1)
  #expect(sample(1, n, .nan) == 1)
  #expect(sample(2, -n) == 1)
  for i in 3...120 { #expect(sample(Double(i), n * 2.25) == 1) }
  #expect(map.cells[.zero]?.binWeights[0] == 0.25)
  #expect(sample(121, n * 2, 2.9) == 0.75)
  #expect(sample(121, SIMD3(0.7, 0, 1), point: SIMD3(0.01, 0, 0)) == 0.75)
  #expect(map.cells.count == 1)
  #expect(map.cells[.zero]?.binWeights[0] == 0.5)
  let revision = map.fadeRevision
  #expect(sample(122, n) == 0.75)
  #expect(map.fadeRevision == revision)
  #expect(sample(123, n * 2) == 0.75)
  let cell = try #require(map.cells[.zero])
  #expect(cell.binWeights == [1, 0, 0, 0, 0, 0, 0])
  #expect(cell.centre == SIMD3(repeating: 0.025) && cell.normal == n)
}

@Test func remeshingCannotRotateTheFrameUnderAStationaryCamera() {
  var map = MeshCoverage()
  for i in 0..<120 {
    let jitter = i.isMultiple(of: 2) ? Float(0.02) : -0.02
    map.observe(point: .zero, normal: SIMD3(0, jitter, 1), camera: SIMD3(0.7, 0, 1),
      time: Double(i), blurPixels: 0)
  }
  #expect(map.cells[.zero]?.filledBins.nonzeroBitCount == 1)
}

@Test func meshCoverageStoragePlateaus() {
  var rule = MeshCoverageRule()
  rule.capacity = 100
  var map = MeshCoverage(rule: rule)
  for frame in 0..<300 {
    // Repeated rays from centre to 48 degrees occupy only two bins.
    let radians = Double(min(frame, 8) * 6) * .pi / 180
    let ray = SIMD3<Float>(Float(sin(radians)), 0, Float(cos(radians)))
    for i in 0..<128 {
      let p = SIMD3(Float(i) / 10, 0, 0)
      let n = SIMD3<Float>(0, 0, 1)
      map.observe(point: p, normal: n, camera: p + ray, time: Double(frame), blurPixels: 0)
    }
  }
  #expect(map.cells.count == 100)
  #expect(map.cells[.zero]?.filledBins.nonzeroBitCount == 2)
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
  #expect(map.cells[rule.key(SIMD3(2, 0, 0))]?.filledBins == 1)
}

@Test func cachedSeamUsesTheNewestFadeWithoutChangingAnInflightDraw() {
  var coverage = MeshCoverage()
  let point = SIMD3<Float>(0.01, 0.01, 0.01)
  let normal = SIMD3<Float>(0, 0, 1)
  let opacity = coverage.observe(point: point, normal: normal, camera: point + normal,
    time: 1, blurPixels: 0)
  let previous = [ScanVertex(point, fade: opacity, hint: .move(normal))]
  let initialRevision = coverage.fadeRevision
  // Only the other anchor sharing this cell gets the next three turns.
  for (i, ray) in [SIMD3<Float>(-0.7, 0.1, 1), SIMD3(0.7, 0.1, 1), SIMD3(0, 0.7, 1)].enumerated() {
    coverage.observe(point: point + SIMD3(0.001, 0, 0), normal: normal,
      camera: point + ray, time: Double(i) + 2, blurPixels: 0)
  }
  #expect(coverage.opacity(at: point) == 0)
  #expect(coverage.fadeRevision != initialRevision)
  let cached = previous.withUnsafeBufferPointer(coverage.refreshedVertices) ?? previous
  #expect(cached.withUnsafeBufferPointer(coverage.refreshedVertices) == nil)
  #expect(previous[0].fade == 0.75)
  #expect(cached[0].fade == 0 && cached[0].hint == .zero)
}

@Test func scanShaderPreservesCameraAndUsesDrawablePixelCentres() throws {
  let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Sources/LiveSplat")
  let shader = try String(contentsOf: root.appendingPathComponent("Shaders/ScanMesh.metal"), encoding: .utf8)
  let renderer = try String(contentsOf: root.appendingPathComponent("ScanMeshRenderer.swift"), encoding: .utf8)
  // Linux cannot link Metal. Guard the CPU/MSL contract in addition to the Apple pixel tests.
  #expect(MemoryLayout<ScanVertex>.stride == 20)
  #expect(shader.contains("device const ScanVertex *vertices"))
  #expect(shader.contains("char4 hint;"))
  #expect(shader.contains("bits.x * 73856093u ^ bits.y * 19349663u ^ bits.z * 83492791u"))
  #expect(shader.contains("floor(world * as_type<float>(grid.y))"))
  #expect(shader.contains("slot = (slot + 1) & grid.x"))
  #expect(shader.contains("model * float4(float3(v.world), 1)"))
  #expect(shader.contains("coverageModel * float4(float3(v.world), 1)"))
  #expect(shader.contains("modelFade(lookup, grid, cells)"))
  #expect(renderer.contains("setVertexBuffer(cells.buffer, offset: 0, index: 5)"))
  #expect(renderer.contains("setVertexBytes(&lookup, length: MemoryLayout<simd_float4x4>.stride, index: 6)"))
  #expect(shader.contains("in.position.xy / targetSize"))
  #expect(shader.contains("fwidth(in.fade)"))
  #expect(shader.contains("float3 grey = float3(luma) * style.stripe.w"))
  #expect(!shader.contains("mix(background, grey"))
  #expect(!renderer.contains("target.pixelFormat == .rgba16Float ? hdr : standard"))
}

@Test func packedWallVerticesCarryFractionalThenZeroFadeInFourthFloat() throws {
  let points: [SIMD3<Float>] = [SIMD3(0, 0, -1.2), SIMD3(0.1, 0, -1.2), SIMD3(0, 0.1, -1.2)]
  let mesh = ScanMesh(vertices: points)
  var map = MeshCoverage()
  let cameras: [SIMD3<Float>] = [.zero, .zero, SIMD3(-0.8, 0.2, 0), SIMD3(0.8, 0.2, 0), SIMD3(0, 0.8, 0)]
  for (frame, camera) in cameras.enumerated() {
    let opacity = points.map {
      map.observe(point: $0, normal: SIMD3(0, 0, 1), camera: camera,
        time: Double(frame), blurPixels: frame == 0 ? 3 : 2)
    }
    let packed = try #require(mesh.packedVertices(opacity: opacity))
    let floats = packed.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
    #expect(floats.count == 15)
    for (i, point) in points.enumerated() {
      let offset = i * 5
      #expect(Array(floats[offset..<(offset + 3)]) == [point.x, point.y, point.z])
      let fade = floats[offset + 3]
      #expect(fade == 1 - Float(frame) / 4)
    }
  }
}

@Test func standingOrbitNeedsAnOverheadViewForTableAndFloor() {
  var coverage = MeshCoverage()
  let up = SIMD3<Float>(0, 1, 0)
  // Phone 65 cm above a table, walking a circle of radius 80 cm.
  for step in 0..<72 {
    let angle = Double(step) * .pi / 36
    let camera = SIMD3<Float>(0.8 * Float(cos(angle)), 0.65, 0.8 * Float(sin(angle)))
    coverage.observe(point: .zero, normal: up, camera: camera, time: Double(step), blurPixels: 1)
  }
  #expect(coverage.cells[.zero]?.filledBins == 0b1111110)
  #expect(coverage.opacity(at: .zero) == 0.25)
  #expect(coverage.observe(point: .zero, normal: up, camera: up * 0.65,
    time: 72, blurPixels: 1) == 0)
}

@Test func smallObjectSideNeedsBothSidesOfTheApproach() {
  var coverage = MeshCoverage()
  let normal = SIMD3<Float>(0, 0, 1)
  // Orbit a 12 cm wide object at 50 cm while dipping toward table height.
  func arc(_ sign: Float, start: Int) {
    for step in 0...11 {
      let angle = Double(step * 5) * .pi / 180
      let camera = SIMD3<Float>(sign * 0.5 * Float(sin(angle)), 0.1 - Float(step) * 0.012,
        0.5 * Float(cos(angle)) - 0.06)
      coverage.observe(point: .zero, normal: normal, camera: camera,
        time: Double(start + step), blurPixels: 1)
    }
  }
  arc(1, start: 0)
  #expect(coverage.opacity(at: .zero) > 0)
  arc(-1, start: 12)
  #expect(coverage.opacity(at: .zero) == 0)
}

/// Geometry sweep only. AppSupport separately replays tilt, depth and motion blur.
@Test func compareThreeAndFourRingSectorsOnWallPasses() {
  var three = 0, four = 0, passes = 0
  for distance: Float in [0.8, 1.2, 1.5] {
    for period in [1.0, 1.5, 2, 3, 4] {
      for phase in 0..<24 {
        for offset: Float in [-0.1, 0, 0.1] {
          var map = MeshCoverage()
          for sample in 0...72 {
            let t = Double(sample) / 12
            let x = Float((t - 3) * 0.3)
            let y = offset + 0.2 * Float(sin(2 * .pi * (t / period + Double(phase) / 24)))
            map.observe(point: .zero, normal: SIMD3(0, 0, 1), camera: SIMD3(x, y, distance),
              time: t, blurPixels: 0)
            if sample == 36 { #expect(map.opacity(at: .zero) > 0) }
          }
          let mask = map.cells[.zero]?.filledBins ?? 0
          #expect(mask & 1 == 1)
          if map.opacity(at: .zero) == 0 { three += 1 }
          if (mask >> 1).nonzeroBitCount >= 4 { four += 1 }
          passes += 1
        }
      }
    }
  }
  print("Wall passes clearing with K=3: \(three)/\(passes), K=4: \(four)/\(passes)")
  #expect(three > four)
}

@Test func stillEvidenceUsesExactRaysAndOneCreditPerExposure() {
  var coverage = MeshCoverage(rule: .model())
  let normal = SIMD3<Float>(0, 0, 1)
  func add(_ angle: Float, _ time: Double, focal: Float = 3000, blur: Float = 0,
    commit: Bool = true) -> Bool
  {
    let a = angle * .pi / 180
    return coverage.still(point: .zero, normal: normal, camera: SIMD3(sin(a), 0, cos(a)),
      time: time, focalPixels: focal, blurPixels: blur, commit: commit)
  }
  #expect(!add(61, 1))
  #expect(!add(0, 1, blur: 2))
  #expect(add(0, 1, blur: 1.9, commit: false))
  #expect(!add(0, 1, focal: 999))
  #expect(!add(45, 1, focal: 1100))
  #expect(add(0, 1, commit: false))
  coverage.observe(point: .zero, normal: normal, camera: normal, time: 1, blurPixels: 0)
  #expect(coverage.cells.isEmpty)
  #expect(add(0, 1, focal: 1000))
  #expect(!add(20, 1))
  #expect(add(1, 2))
  #expect(add(14, 3))
  #expect(coverage.opacity(at: .zero) == 0.5)
  #expect(!add(0, 4))
  #expect(add(16, 4))
  #expect(coverage.opacity(at: .zero) == 0)
  #expect(!add(50, 5))
  coverage = MeshCoverage(rule: .model(detail: 0.002))
  #expect(add(30, 1))
  #expect(add(55, 2))
  #expect(add(-30, 3))
  #expect(coverage.opacity(at: .zero) > 0)
  #expect(add(0, 4, focal: 500))
  #expect(coverage.opacity(at: .zero) == 0)
}

@Test func modelCellHashUsesSignedKeysLinearProbesAndOneStateByte() {
  #expect(MeshCellTable.hash(SIMD3(-1, 2, -3)) == 147163718)
  var map = MeshCoverage(rule: .model())
  #expect(map.rule.key(SIMD3(-0.05, 0.05, -0.001)) == SIMD3(-1, 1, -1))
  let first = SIMD3<Float>(-0.02, 0.02, -0.02)
  let second = first + SIMD3<Float>(0.8, 0, 0)
  let normal = SIMD3<Float>(0, 0, 1)
  for (i, x) in [Float(0), 0.01, 0.4].enumerated() {
    for point in i == 0 ? [first, second] : [first] {
      map.still(point: point, normal: normal, camera: point + SIMD3(x, 0, 1),
        time: Double(i), focalPixels: 2830, blurPixels: 1, commit: true)
    }
  }
  let table = MeshCellTable(map)
  #expect(table.state(map.rule.key(first)) == 15)
  #expect(table.state(map.rule.key(second)) == 9)
  let highlighted = MeshCellTable(map, creditedAt: 2)
  #expect(highlighted.state(map.rule.key(first)) == 31)
  #expect(highlighted.state(map.rule.key(second)) == 9)
  #expect(table.state(.zero) == 0)
  #expect(MemoryLayout<SIMD4<Int32>>.stride == 16)
}

@Test func unsignedShaderProbeFollowsCommittedWorldCellsAndCollisions() {
  var coverage = MeshCoverage(rule: .model())
  for x: Int32 in [.min, -50000, -1, 0, 1, 50000, .max] {
    let key = SIMD3(x, x &* 37, 42 &- x)
    #expect(MeshCellTable.hash(key) == MeshCellTable.shaderHash(key))
  }
  let point = SIMD3<Float>(-0.024, 0.324, -1.124)
  let other = point + SIMD3<Float>(0.8, 0, 0)
  #expect(coverage.modelFade(at: point) == 1)
  for candidate in [point, other] {
    let committed = coverage.still(point: candidate, normal: [0,0,1], camera: candidate + [0,0,1],
      time: 1, focalPixels: 2830, blurPixels: 1, commit: true)
    #expect(committed)
    #expect(coverage.modelFade(at: candidate) == 0.5)
  }
  for i in 2...3 {
    let committed = coverage.still(point: point, normal: [0,0,1], camera: point + [0.4,0,1],
      time: Double(i), focalPixels: 2830, blurPixels: 1, commit: true)
    #expect(committed)
  }
  #expect(coverage.modelFade(at: point) == 0)
  #expect(coverage.modelFade(at: other) == 0.5)
  for i in -40...40 {
    let p = point + SIMD3<Float>(Float(i) * 0.05, 0, 0)
    #expect(coverage.modelFade(at: p) == coverage.opacity(at: p))
  }
}

/// Diagnosis 7.2: ARKit nudges some anchor almost every frame. A realign must visit only
/// that anchor's cells, so its cost stays flat while the scan keeps growing.
@Test func realignVisitsOnlyTheMovedAnchorsCellsAsTheScanGrows() {
  var coverage = MeshCoverage()
  var anchors: [UUID] = []
  var time = 1.0
  var work: [Int] = []
  func observe(_ anchor: UUID, base: SIMD3<Float>) {
    for i in 0..<10 {
      let point = base + SIMD3(Float(i) * 0.05 + 0.025, 0.025, 0.025)
      coverage.observe(point: point, normal: SIMD3(0, 0, 1), camera: point + SIMD3(0, 0, 1),
        time: time, blurPixels: 0, anchor: anchor)
    }
  }
  for step in 0..<300 {
    time += 0.1
    let anchor = UUID()
    anchors.append(anchor)
    observe(anchor, base: SIMD3(0, Float(step) * 0.1, 0))
    // One older anchor moves by one voxel along x.
    let moved = anchors[step / 2]
    let shift = SIMD3<Float>(0.05, 0, 0)
    coverage.realign(changed: [moved], removed: []) { _, value, position in
      position ? value + shift : value
    }
    work.append(coverage.realignWork)
  }
  #expect(coverage.cells.count == 3000)
  #expect(work.allSatisfy { $0 == 10 })
}

@Test func incrementalRealignMovesKeepsAndDropsCellsLikeTheFullRebuild() {
  var coverage = MeshCoverage()
  let a = UUID(), b = UUID()
  let p = SIMD3<Float>(0.025, 0.025, 0.025)
  let q = SIMD3<Float>(0.125, 0.025, 0.025)
  coverage.observe(point: p, normal: SIMD3(0, 0, 1), camera: p + SIMD3(0, 0, 1), time: 1, blurPixels: 0, anchor: a)
  coverage.observe(point: q, normal: SIMD3(0, 0, 1), camera: q + SIMD3(0, 0, 1), time: 2, blurPixels: 0, anchor: b)
  let before = coverage.opacity(at: p)
  #expect(before < 1)
  // a moves onto b's voxel. b's history is newer, so it wins the seam.
  #expect(coverage.realign(changed: [a], removed: []) { _, v, position in position ? v + SIMD3(0.1, 0, 0) : v })
  #expect(coverage.cells.count == 1)
  #expect(coverage.opacity(at: p) == 1)
  #expect(coverage.realignWork == 1)
  // Removing b drops its cell; a realign of an unknown anchor touches nothing.
  #expect(coverage.realign(changed: [], removed: [b]) { _, v, _ in v })
  #expect(coverage.cells.isEmpty)
  #expect(!coverage.realign(changed: [UUID()], removed: []) { _, v, _ in v })
  // New cells still reserve slots after the swap-removes.
  coverage.observe(point: p, normal: SIMD3(0, 0, 1), camera: p + SIMD3(0, 0, 1), time: 3, blurPixels: 0, anchor: a)
  #expect(coverage.cells.count == 1)
}
