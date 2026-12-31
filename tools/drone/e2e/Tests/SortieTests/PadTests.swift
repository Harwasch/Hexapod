import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import Sortie

@Test func raisedPadIsPhysicalAndTheSpinSeesIt() throws {
  let box = try PadStudy(site: "factory-centre", seed: 2, setup: .box)
  let plain = try PadStudy(site: "factory-centre", seed: 2, setup: .floor)
  let support = try #require(box.world.boxes.last)
  #expect(box.world.boxes.count == plain.world.boxes.count + 1)
  #expect(abs(support.high.y - 0.70) < 1e-10)
  #expect(abs(box.world.launch.position.y - 0.732) < 1e-10)
  let scan = box.capture()
  #expect(scan.launch == box.world.launch)
  #expect(
    scan.keyframes.contains { f in
      let d = f.depth
      let without = plain.world.depth(
        camera: d.camera, lens: d.lens, width: d.width, height: d.height)
      return zip(d.metres, without.metres).contains { $0 > 0 && $1 - $0 > 0.5 }
    })
  #expect(throws: DroneFailure.self) { try PadStudy(site: "bad", seed: 2, setup: .box) }
  #expect(throws: DroneFailure.self) { try PadStudy(site: "home", seed: 0, setup: .box) }
}

@Test func lowSpinStaysBesideTheSupportAndFacesForward() throws {
  let trial = try PadStudy(site: "home", seed: 3, setup: .both)
  let scan = trial.capture()
  let extra = scan.keyframes.suffix(37)
  let start = try #require(extra.first)
  let end = try #require(extra.last)
  #expect(abs(end.picture.time - start.picture.time - 14.4) < 1e-8)
  #expect(abs(end.picture.time - 31.9) < 1e-8)
  for f in extra {
    let p = f.depth.camera.position - trial.ground
    #expect((0.15...0.4).contains(p.y) && p.x > 0.4)
    #expect(f.depth.positionBound! > 0)
  }
  #expect(abs(start.depth.camera.rotation.y) < 0.01)
  #expect(abs(end.depth.camera.rotation.y) < 0.01)
}

@Test func palmSpinArrivesBeforeTheOperatorAndReleaseStopsTheShake() throws {
  let study = try PadStudy(site: "factory", seed: 4, setup: .palm)
  let world = study.world
  let last = try #require(study.capture().keyframes.last)
  #expect((last.depth.camera.position - world.launch.position).norm < 0.03)
  #expect((study.held(0.5).offset - study.held(0.6).offset).norm > 0)
  #expect(study.held(2).offset == .zero)
  let empty = world.render(camera: world.launch).picture
  let held = study.palmScene(1).render(camera: world.launch).picture
  let half = empty.luma.count / 2
  #expect(empty.luma.prefix(half) == held.luma.prefix(half))
  #expect(empty.luma.suffix(half) != held.luma.suffix(half))
}
