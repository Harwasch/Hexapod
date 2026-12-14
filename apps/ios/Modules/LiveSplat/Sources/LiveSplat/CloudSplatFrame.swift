import Foundation

/// Invert placement.json's canonical = scale * R * ARKit + translation.
/// Without a verified training frame, present the ENU splat upright alone.
public struct CloudSplatFrame: Sendable, Encodable {
  public let aligned: Bool
  private let x, y, z, translation: SIMD3<Float>
  private struct Capture: Decodable {
    struct Metadata: Decodable { let entityPlacement: EntityPlacement }
    struct EntityPlacement: Decodable {
      let arkitTrainingFrameVerified: Bool
      let placement: Placement
    }
    struct Placement: Decodable {
      let rotation: [[Double]]
      let translation: [Double]
      let scale: Double
    }
    let metadata: Metadata
  }
  public init(catalog: Data?) {
    if let catalog,
      let entity = try? JSONDecoder().decode(Capture.self, from: catalog).metadata.entityPlacement,
      entity.arkitTrainingFrameVerified,
      entity.placement.rotation.count == 3, entity.placement.rotation.allSatisfy({ $0.count == 3 }),
      entity.placement.translation.count == 3,
      Float(entity.placement.scale).isFinite, Float(entity.placement.scale) > 0,
      entity.placement.translation.allSatisfy({ Float($0).isFinite }),
      (try? SplatCamera(
        cameraToWorld: SplatMatrix(entity.placement.rotation.flatMap { $0 }),
        position: .zero, fx: 1, fy: 1, cx: 0, cy: 0, width: 1, height: 1)) != nil
    {
      let p = entity.placement
      let s = Float(p.scale)
      x = SIMD3<Float>(p.rotation[0].map(Float.init)) / s
      y = SIMD3<Float>(p.rotation[1].map(Float.init)) / s
      z = SIMD3<Float>(p.rotation[2].map(Float.init)) / s
      translation = SIMD3<Float>(p.translation.map(Float.init))
      aligned = true
    } else {
      x = SIMD3(1, 0, 0)
      y = SIMD3(0, 0, -1)
      z = SIMD3(0, 1, 0)
      translation = .zero
      aligned = false
    }
  }
  func apply(_ v: SIMD4<Float>) -> SIMD4<Float> {
    let a = v.xyz3 - translation * v.w
    return SIMD4(x * a.x + y * a.y + z * a.z, v.w)
  }
}
