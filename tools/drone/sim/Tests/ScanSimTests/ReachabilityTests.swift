import DroneKit
import DroneSimulated
import Testing

@testable import ScanSim

@Test func floodThroughBarnOpeningOnlyWhenOpen() {
  var world = SimulatedWorld(site: .barn)
  let k = SIMD3<Int>(0, 0, -8)
  let before = Reachability(world)
  #expect(before.occupied[before.index(k)] == 1)
  world.closeDoor()
  let after = Reachability(world)
  #expect(after.occupied[after.index(k)] != 1)
}

@Test func simulatedSkyIsNeverRangeEvidence() async {
  let drone = SimulatedDrone(world: .init(site: .courtyard))
  _ = await drone.connect()
  try? await drone.takeOff()
  try? await drone.setGimbal(pitch: 1.05)
  let state = await drone.advance(by: 4)
  var model = NoiseModel(seed: 1)
  let video = state.video!
  let truth = video.world.depth(camera: video.camera, width: 48, height: 27)
  let noisy = model.view(video, estimate: video.camera)
  #expect(truth.metres.contains(0))
  for i in truth.metres.indices where truth.metres[i] == 0 {
    #expect(noisy.clearRanges?.metres[i] == 0)
  }
}

@Test func beyondRangeObjectsCannotHideANearbyWitness() {
  let w = SimulatedWorld(site: .factory)
  let p = SIMD3<Double>(0, 1.26, 6)
  let local = w.boxes.dropFirst().filter { $0.distance(from: p) <= 5.001 }
  #expect(!local.isEmpty && local.count < w.boxes.count - 1)
  for x in -8...8 {
    for z in 2...14 {
      let patch = Surface.Patch(
        centre: .init(Double(x) / 2, 0, Double(z)), normal: .init(0, 1, 0), area: 1)
      #expect(patch.visible(p, local) == patch.visible(p, Array(w.boxes.dropFirst())))
    }
  }
}

@Test func stagingNeverUsesAnUnreachableRoom() throws {
  var w = SimulatedWorld(home: 2)
  #expect(try ScanSim.stages(w, batteries: 1).count == 1)
  let open = try ScanSim.stages(w, batteries: 2)
  #expect(open.count == 2)
  #expect(open[1].launch.position.z < (w.doorway?.z ?? 0))
  w.closeDoor()
  #expect(try ScanSim.stages(w, batteries: 2).count == 1)
  #expect(try ScanSim.stages(SimulatedWorld(home: 3), batteries: 2).count == 1)
}
