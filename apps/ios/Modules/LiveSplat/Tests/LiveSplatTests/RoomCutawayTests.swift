import Foundation
import Testing

@testable import LiveSplat

@Test func wallsFaceOutwardAndCeilingOnlyCutsFromAbove() throws {
  var mesh = ScanMesh()
  for z: Float in [-2, 2] {
    mesh.append(
      ScanMesh(
        vertices: [SIMD3(-2, -1, z), SIMD3(2, -1, z), SIMD3(0, 2, z)],
        faces: [.init(SIMD3(0, 1, 2), classification: 1)]))
  }
  for kind: UInt8 in [2, 3] {
    let y: Float = kind == 2 ? -1 : 2
    mesh.append(
      ScanMesh(
        vertices: [SIMD3(-2, y, -2), SIMD3(2, y, -2), SIMD3(0, y, 2)],
        faces: [.init(SIMD3(0, 1, 2), classification: kind)]))
  }
  let room = RoomCutaway(mesh: mesh)
  #expect(room.slabs.count == 3)
  #expect(MemoryLayout<RoomSlab>.stride == 64)
  #expect(room.active(eye: .zero, enabled: true).isEmpty)
  #expect(room.active(eye: SIMD3(0, -5, 0), enabled: true).isEmpty)
  let outside = SIMD3<Float>(0, 0, 4)
  #expect(room.active(eye: outside, enabled: false).isEmpty)
  #expect(room.active(eye: SIMD3(0, 3, 4), enabled: true).count == 2)
  let cuts = room.active(eye: outside, enabled: true)
  let cut = try #require(cuts.first)
  #expect(cuts.count == 1)
  #expect(cut.contains(SIMD3(0, 0, 2.05)))
  #expect(!cut.contains(SIMD3(0, 0, 1.5)))
  #expect(!cut.contains(SIMD3(0, 0, -2)))
  #expect(!cut.contains(SIMD3(4, 0, 2)))
  let ray = SIMD3<Float>(0, 0, -1)
  #expect(mesh.hit(eye: outside, ray: ray, cuts: [])?.z == 2)
  #expect(mesh.hit(eye: outside, ray: ray, cuts: cuts)?.z == -2)
}

@Test func orbitPanIsInScreenAxesAndScalesWithDistance() {
  var camera = SplatOrbit()
  camera.pitch = 0
  camera.pan(x: 50, y: -25, viewportHeight: 100, focal: 2)
  #expect(camera.center == SIMD3(-1, -0.5, 0))
}

@Test func gaussianShaderRejectsCentresInsideTheSameSlabsWithoutSorting() throws {
  let sources = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(
      "Sources/LiveSplat")
  let shader = try String(
    contentsOf: sources.appendingPathComponent("Shaders/SavedSplat.metal"), encoding: .utf8)
  #expect(shader.contains("insideCut(g.position.xyz, cuts[i])"))
  let predicate = try String(
    contentsOf: sources.appendingPathComponent("Shaders/RoomSlab.h"), encoding: .utf8)
  for axis in ["plane", "u", "v"] {
    #expect(predicate.contains("abs(dot(d, s.\(axis).xyz)) <= s.\(axis).w"))
  }
}

@Test func floorLocatesInteriorWhenTheSessionStartedOutsideThisRoom() {
  let mesh = ScanMesh(vertices: [
    SIMD3(3,-1,-2), SIMD3(7,-1,-2), SIMD3(5,-1,2),
    SIMD3(3,-1,-2), SIMD3(3,2,0), SIMD3(3,-1,2)
  ], faces: [
    .init(SIMD3(0,1,2), classification: 2), .init(SIMD3(3,4,5), classification: 1)
  ])
  let room = RoomCutaway(mesh: mesh)
  #expect(room.active(eye: SIMD3(5,0,0), enabled: true).isEmpty)
  #expect(room.active(eye: .zero, enabled: true).count == 1)
}
