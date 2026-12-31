import DroneKit
import Foundation

extension SimulatedWorld {
  /// Short tracker fixture. Same turf as the property with exposed soil
  /// (lower contrast mineral grain). One wall is visible only near launch.
  public init(pastureSeed seed: UInt64) {
    home = 9
    self.seed = seed
    var noise = Noise(state: seed)
    wind = V(0.6 + noise.sample() * 0.25, 0, 0.25)
    doorway = nil
    space = ScanSpace(
      outline: [[-15, -65], [15, -65], [15, 65], [-15, 65]],
      floor: 0, ceiling: 12, throughDoorways: false)
    launch.position.z = 50
    boxes = [
      SimBox([-15, -0.15, -65], [15, 0, 65], .turf, 0x8f9f63),
      SimBox([1.7, 0, 45.9], [5, 3.35, 46], .oak, 0x945635),
    ]
    for z in [-36.0, -16, 6, 28] {
      let x = noise.sample()
      let r = 3.5 + noise.sample()
      boxes.append(SimBox([x - r, 0, z - r], [x + r, 0.002, z + r], .stone, 0x947551))
    }
  }
}
