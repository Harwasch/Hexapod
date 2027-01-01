import DroneKit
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
