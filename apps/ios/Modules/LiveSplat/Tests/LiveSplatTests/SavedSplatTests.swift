import Foundation
import Testing
@testable import LiveSplat

@Test func savedSplatRoundTripsWorldPoseAndRejectsBrokenPLY() throws {
  let g = try Gaussian(position: SplatVector(1, 2, 3), scale: SplatVector(0.02, 0.03, 0.01),
    rotation: [1, 0, 0, 0], opacity: 0.8, color: SplatVector(0.2, 0.4, 0.8))
  #expect(MemoryLayout<SavedGaussian>.stride == 80)
  let data = try SplatPLY.encode([g])
  let saved = try SavedSplat(data: data)
  #expect(saved.gaussians.count == 1)
  #expect(saved.center == SIMD3<Float>(1, 2, 3))
  #expect(abs(saved.gaussians[0].color.w - 0.8) < 1e-6)
  #expect(abs(saved.gaussians[0].axisX.x - 0.02) < 1e-6)
  #expect(throws: LiveSplatError.self) { try SavedSplat(data: data.dropLast()) }
  #expect(throws: LiveSplatError.self) { try SavedSplat(data: Data("bad".utf8)) }
}
@Test func savedOrbitIsOrthonormalAndZoomIsBounded() {
  var orbit = SplatOrbit()
  orbit.drag(x: 123, y: 100_000)
  orbit.zoom(factor: 1_000_000)
  #expect(orbit.distance == 0.1)
  let p = orbit.pose
  var length: Float = 0
  var dot: Float = 0
  for row in 0..<3 { length += p[row*4]*p[row*4]; dot += p[row*4]*p[row*4+1] }
  #expect(abs(length - 1) < 1e-6)
  #expect(abs(dot) < 1e-6)
  let previous = orbit.distance
  orbit.zoom(factor: .nan)
  #expect(orbit.distance == previous)
}

@Test func savedSplatSortsFarToNearAndPreservesRotatedCovariance() throws {
  let near = try Gaussian(position: SplatVector(0, 0, -1), scale: SplatVector(0.02, 0.03, 0.01),
    rotation: [1, 0, 0, 0], opacity: 0.8, color: SplatVector(1, 0, 0))
  let far = try Gaussian(position: SplatVector(0, 0, -3), scale: SplatVector(0.02, 0.03, 0.01),
    rotation: [1, 0, 0, 1], opacity: 0.8, color: SplatVector(0, 1, 0))
  let saved = try SavedSplat(data: SplatPLY.encode([near, far]))
  let identity: [Float] = [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]
  let indices = saved.sortedIndices(viewRows: identity)
  #expect(indices.withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) } == 1)
  #expect(abs(saved.gaussians[1].axisX.x) < 1e-6)
  #expect(abs(saved.gaussians[1].axisX.y - 0.02) < 1e-6)
  #expect(saved.sortedIndices(viewRows: []).isEmpty)
}

@Test func cloudTransformsCentresAndCovarianceOnlyFromVerifiedMetadata() throws {
  let metadata = """
  {"metadata":{"entityPlacement":{"arkitTrainingFrameVerified":true,"placement":{
    "rotation":[[0,-1,0],[1,0,0],[0,0,1]],"scale":2,"translation":[1,2,3]}}}}
  """
  let g = try Gaussian(position: SplatVector(1, 4, 3), scale: SplatVector(0.5, 0.5, 0.5),
    rotation: [1,0,0,0], opacity: 0.8, color: SplatVector(1,0,0))
  let data = try SplatPLY.encode([g,g,g])
  let frame = CloudSplatFrame(catalog: Data(metadata.utf8))
  #expect(frame.aligned)
  let scene = try SavedSplat(data: data, cloud: frame, displayLimit: 1)
  #expect(scene.gaussians.count == 1)
  #expect(scene.center == SIMD3(1,0,0))
  #expect(scene.gaussians[0].axisX == SIMD4(0,-0.25,0,0))
  let unverified = metadata.replacingOccurrences(of: "true", with: "false")
  let upright = CloudSplatFrame(catalog: Data(unverified.utf8))
  #expect(!upright.aligned)
  #expect(try SavedSplat(data: data, cloud: upright).center == SIMD3(1,3,-4))
  #expect(!CloudSplatFrame(catalog: nil).aligned)
}

@Test func radixOrderIsStableAcrossSignsAndFocusPicksFrontSample() throws {
  let points = try [1, -2, 0, -1, 1, -2].map { z in
    try Gaussian(position: SplatVector(0,0,Double(z)), scale: SplatVector(1,1,1),
      rotation: [1,0,0,0], opacity: 0.8, color: SplatVector(1,0,0))
  }
  let compact = SavedSplatSortData(scene: try SavedSplat(data: SplatPLY.encode(points)))
  let order = compact.sortedIndices(viewRows: [1,0,0,0, 0,1,0,0, 0,0,1,100, 0,0,0,1])
  #expect(order == [UInt32(1),5,3,2,0,4].withUnsafeBytes { Data($0) })
  #expect(compact.hit(eye: .zero, ray: SIMD3(0,0,-1), cuts: []) == SIMD3(0,0,-1))
}
