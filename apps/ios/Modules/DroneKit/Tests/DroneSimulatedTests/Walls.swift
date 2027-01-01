import DroneKit
import Testing

@testable import DroneSimulated

@Test func surfaceIdentityUsesTheOrientedPlane() {
  let wall = SurfaceGrain(17, plane: -3, axis: 2, upper: true)
  #expect(wall == SurfaceGrain(17, plane: -3, axis: 2, upper: true))
  for other in [
    SurfaceGrain(17, plane: 3, axis: 2, upper: true),
    SurfaceGrain(17, plane: -3, axis: 2, upper: false),
    SurfaceGrain(17, plane: -3, axis: 1, upper: true),
    SurfaceGrain(18, plane: -3, axis: 2, upper: true),
  ] {
    #expect(wall.seed != other.seed && wall.u != other.u && wall.v != other.v)
  }
}

@Test func spinAndCameraSeeOneFinishWithoutChangingDepth() throws {
  var world = SimulatedWorld(home: 1, seed: 7)
  let initial = world.spinScan()
  #expect(world.walls == .same)
  world.walls = .own
  let spin = world.spinScan()
  #expect(initial.keyframes.count == spin.keyframes.count)
  for (a, b) in zip(initial.keyframes, spin.keyframes) {
    let drone = world.render(camera: b.depth.camera)
    #expect(drone.picture.luma == b.picture.luma)
    #expect(drone.picture.rgb == b.picture.rgb)
    #expect(b.depth.metres == a.depth.metres)
    #expect(a.picture.luma != b.picture.luma)
  }
}
