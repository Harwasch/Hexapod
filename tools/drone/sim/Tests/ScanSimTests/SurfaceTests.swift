import DroneKit
import DroneSimulated
import Testing

@testable import ScanSim

@Test func areaNeedsParallax() {
  let w = SimulatedWorld()
  let s = Surface(w)
  #expect(s.area > 40)
  #expect(s.coverage == 0)
  var patch = Surface.Patch(centre: .init(0, 0, 0), normal: .init(0, 1, 0), area: 1)
  patch.first = patch.visible(.init(0, 1, 0), w.boxes)
  #expect(patch.first != nil)
  #expect(patch.visible(.init(0, 2, 0), w.boxes) == nil)
  #expect(patch.visible(.init(0, 1, 0.5), w.boxes) != nil)
  #expect(patch.visible(.init(0, -1, 0.5), w.boxes) == nil)
}

@Test func doorCutsReachableSurface() {
  var w = SimulatedWorld(home: 1)
  let open = Surface(w).area
  w.closeDoor()
  #expect(Surface(w).area < open)
}

@Test func sensorAddsHolesAndUncertainty() async {
  let drone = SimulatedDrone()
  _ = await drone.connect()
  let s = await drone.advance(by: 0.2)
  let estimate = s.estimate()
  var sensor = NoiseModel(seed: 1)
  let view = sensor.view(s.video!, estimate: estimate.camera!)
  #expect(view.relativeError > 0)
  #expect(view.metres.contains(0))
  #expect(view.metres.contains { $0 > 0 })
  #expect(view.time < s.now)
}
