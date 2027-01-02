import DroneKit
import DroneSimulated
import Testing

@testable import DroneSupport

@Test func cloudHasFixedMemory() {
  var cloud = DroneCloud(limit: 1)
  var depth = DepthView(
    time: 1, width: 2, height: 2, metres: [1, .nan, -1, 2], lens: testLens, camera: testPose,
    relativeError: 0.1)
  let frame = CameraFrame(time: 1, width: 2, height: 2, luma: [255, 0, 0, 0], lens: testLens)
  cloud.add(depth, frame: frame)
  #expect(cloud.points.count == 1)
  #expect(cloud.points[0].color.x == 1)
  depth.time = 0
  cloud.add(depth, frame: frame)
  #expect(cloud.points.count == 1)
}

#if DEBUG
  @Test func theRehearsedLandingAsksFirst() {
    var demo = DroneWalkthrough()
    demo.land = true
    demo.action()
    demo.advance(4.3)
    for _ in 0..<3 {
      demo.action()
      demo.advance(2)
    }
    demo.action()
    for _ in 0..<4 { demo.advance(2) }
    #expect(demo.flow.stage == .home && demo.clear?.first == true)
    demo.answerLanding(false)
    demo.advance(4)
    #expect(demo.flow.stage == .home && demo.clear == nil)
    demo.advance(1.1)
    #expect(demo.clear?.first == false)
    demo.answerLanding(true)
    #expect(demo.flow.stage == .land && demo.clear == nil)
    demo.advance(3)
    #expect(demo.flow.stage == .swap)
  }

  @Test func rehearsal() {
    var demo = DroneWalkthrough()
    demo.action()
    demo.advance(4.3)
    #expect(demo.flow.stage == .space)
    for i in 0..<2 {
      if i == 1 { demo.swap() }
      demo.action()
      demo.advance(2)
      demo.action()
      demo.advance(2)
      demo.action()
      demo.action(0.5)
      #expect(demo.flow.stage == .ready)
      demo.action()
      demo.advance(2)
      demo.advance(2)
      demo.advance(2)
      #expect(demo.flow.stage == .explore)
      if i == 1 { demo.action() } else { demo.advance(6) }
      demo.advance(2)
      #expect(demo.flow.stage == .land)
      demo.advance(3)
      #expect(demo.flow.stage == .swap)
    }
    demo.action()
    demo.advance(4)
    demo.advance(3)
    #expect(demo.flow.stage == .done)
  }
#endif

#if DEBUG
  @Test func fixtureDrawsBothSidesOfCutaway() {
    let points = DroneFixture.scene()
    #expect(points.contains { $0.position.w < 0 })
    #expect(points.contains { $0.position.w > 0.9 })
    #expect(
      points.allSatisfy {
        $0.position.x.isFinite && $0.position.y.isFinite && $0.position.z.isFinite
      })
  }
#endif

/// What the phone saw is grey until the drone has been there, and no grey is left between colours.
@Test func aColourTakesThePlaceOfTheGreyAroundIt() {
  var cloud = DroneCloud()
  // Neighbouring pixels 2.5 cm apart at 2 m, as in a real picture.
  let lens = Lens(fx: 10, fy: 10, cx: 0.5, cy: 0.5, calibrated: true)
  func look(_ time: Double, at x: Double, before: Bool) {
    let frame = CameraFrame(
      time: time, width: 8, height: 8, luma: Array(repeating: 128, count: 64), lens: lens)
    let view = DepthView(
      time: time, width: 8, height: 8, metres: Array(repeating: 2, count: 64), lens: lens,
      camera: Pose(position: World(x, 0, 0), rotation: .init(0, 0, 0, 1)), relativeError: 0.01)
    cloud.add(view, frame: frame, before: before)
  }
  look(1, at: 0, before: true)
  let grey = cloud.points.count
  #expect(grey > 0 && cloud.points.allSatisfy { $0.position.w == 2 })
  // The wall it looks at faces the camera.
  #expect(cloud.points.allSatisfy { $0.normal.z > 0.99 })
  look(2, at: 0.03, before: false)
  #expect(cloud.points.contains { $0.position.w == 0 })
  #expect(!cloud.points.contains { $0.position.w > 1 })
  look(3, at: 20, before: false)
  #expect(cloud.points.allSatisfy { $0.position.w < 1 })
}

/// The home people see first: lived in, with air to start in and nothing in the door.
@Test func theFurnishedHomeLeavesTheDroneItsWay() throws {
  let bare = SimulatedWorld(home: 2)
  var home = bare
  home.furnish()
  #expect(home.boxes.count > bare.boxes.count + 40)
  let door = try #require(home.doorway)
  for height in stride(from: 0.2, through: 1.4, by: 0.2) {
    #expect(home.clearance(at: World(0, height, 0), halfExtents: World(0.12, 0.03, 0.12)) >= 0.05)
  }
  for step in stride(from: -0.8, through: 0.8, by: 0.2) {
    let p = World(door.x, 1.23, door.z + step)
    #expect(home.clearance(at: p, halfExtents: World(0.12, 0.03, 0.12)) > 0.5)
  }
}
