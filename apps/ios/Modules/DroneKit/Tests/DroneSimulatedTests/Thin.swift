import DroneKit
import Foundation
import Testing

@testable import DroneSimulated

@Test func thinObjectsKeepPhysicalHitsBehindBackgroundColour() throws {
  var control = SimulatedWorld(home: 1, seed: 10)
  var trial = SimulatedWorld(home: 1, seed: 10, thin: .wall)
  control.walls = .own
  trial.walls = .own
  #expect(control.thin == .dark)
  #expect(control.boxes == Array(trial.boxes.dropLast()))
  let pole = try #require(trial.boxes.last)
  #expect(pole.low.y == 0 && pole.high.y == trial.space.ceiling)
  #expect(pole.intersects(from: [0, 1.26, 0], to: [-0.8, 1.26, -2.2]))
  #expect(!pole.intersects(from: control.launch.position, to: [0, 1.5, 0],
    halfExtents: .init(repeating: 0.5)))
  var background = control
  background.boxes.removeAll { $0.finish == .brass }
  let objects = trial.boxes.filter { $0.finish == .brass }
  #expect(objects.count == 6)
  for box in objects {
    let p = (box.low + box.high) / 2
    let view = SimulatedWorld.pose(at: p + V(0, 0, -0.20), yaw: .pi)
    let image = trial.render(camera: view)
    let behind = background.render(camera: view)
    #expect(image.picture.rgb == behind.picture.rgb)
    #expect(image.picture.luma == behind.picture.luma)
    #expect(image.depth.metres != behind.depth.metres)
    let centre = 135 * 480 + 240
    #expect(image.depth.metres[centre] > 0 && image.depth.metres[centre] < 0.2)
    #expect(image.depth.metres[centre] < behind.depth.metres[centre])
    if box != pole {
      let dark = control.render(camera: view)
      #expect(image.picture.luma[centre] != dark.picture.luma[centre])
      #expect(image.depth.metres[centre] == dark.depth.metres[centre])
    }
  }
}
