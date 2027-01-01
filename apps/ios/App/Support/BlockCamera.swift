import Foundation

/// The two parts of the place snapshot change independently of one another.
struct BlockDetail: Sendable {
  let models: PlaceModels
  let versions: [Int?]

  init?(_ latest: PlaceModels?, loaded: PlaceModels?, testing: Bool) {
    guard !testing, let latest, let loaded, loaded.feed.scene == latest.feed.scene,
      loaded.parts == latest.parts, latest.blockVersions.contains(where: { ($0 ?? 0) > 0 }) else { return nil }
    models = latest
    versions = latest.blockVersions.map { ($0 ?? 0) > 0 ? $0 : nil }
  }
}

/// Both the orbit and a scan placement are rigid. Their inverse rotation is the transpose.
struct BlockCamera {
  struct Pose {
    var x = SIMD3<Double>(1, 0, 0), y = SIMD3<Double>(0, 1, 0), z = SIMD3<Double>(0, 0, 1)
    var at = SIMD3<Double>()

    func local(_ v: SIMD3<Double>) -> SIMD3<Double> {
      SIMD3((v * x).sum(), (v * y).sum(), (v * z).sum())
    }
  }

  let camera: Pose
  let width, height, scale, degrees: Double
  let horizontal: Bool

  func view(in scan: Pose) -> BlockChoice.View? {
    guard width > 0, height > 0, scale > 0, degrees > 0, degrees < 180 else { return nil }
    // SceneKit's symmetric perspective is specified along projectionDirection.
    let focal = (horizontal ? width : height) / (2 * tan(degrees * .pi / 360))
    let eye = scan.local(camera.at - scan.at)
    let forward = -scan.local(camera.z)
    let right = scan.local(camera.x) * (2 * focal / width)
    let up = scan.local(camera.y) * (2 * focal / height)
    let planes = [forward + right, forward - right, forward + up, forward - up].map {
      SIMD4($0, -($0 * eye).sum())
    }
    let pixels = focal * min(scale, 2)
    guard pixels.isFinite, planes.allSatisfy({ $0.x.isFinite && $0.y.isFinite && $0.z.isFinite && $0.w.isFinite })
    else { return nil }
    return .init(eye: eye, planes: planes, pixels: pixels)
  }
}
