import Foundation
import Testing
@testable import LiveSplat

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
      coverage.still(point: point, normal: SIMD3(0, 0, 1), camera: point + SIMD3(0, 0, 1),
        time: time, focalPixels: 2830, blurPixels: 0, commit: true, anchor: anchor)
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
  coverage.still(point: p, normal: SIMD3(0, 0, 1), camera: p + SIMD3(0, 0, 1), time: 1, focalPixels: 2830, blurPixels: 0, commit: true, anchor: a)
  coverage.still(point: q, normal: SIMD3(0, 0, 1), camera: q + SIMD3(0, 0, 1), time: 2, focalPixels: 2830, blurPixels: 0, commit: true, anchor: b)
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
  coverage.still(point: p, normal: SIMD3(0, 0, 1), camera: p + SIMD3(0, 0, 1), time: 3, focalPixels: 2830, blurPixels: 0, commit: true, anchor: a)
  #expect(coverage.cells.count == 1)
}
