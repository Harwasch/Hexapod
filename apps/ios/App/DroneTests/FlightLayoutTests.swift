import DroneKit
import Foundation
import Testing

@testable import DroneSupport

private let phones = [
  CGSize(width: 320, height: 568), CGSize(width: 375, height: 667),
  CGSize(width: 375, height: 730), CGSize(width: 414, height: 736), CGSize(width: 375, height: 812), CGSize(width: 390, height: 844),
  CGSize(width: 430, height: 932),
]
private let drone = World(1.3, 1.32, -0.7)

private func layouts(_ size: CGSize) -> [FlightLayout] {
  DroneStage.allCases.filter { $0.step == 4 }.flatMap { stage in
    FlightCard.allCases.flatMap { card in
      [false, true].map {
        FlightLayout(size: size, stage: stage, card: card, largeText: $0,
          bottomInset: size.height > 700 ? 34 : 0)
      }
    }
  }
}

private func view(_ layout: FlightLayout, follow: Bool, zoom: Double = 1) -> RoomViewpoint {
  layout.viewpoint(following: follow, point: drone, centre: World(0, 1, 0),
    width: 5, depth: 4, axis: 0.25, hand: World(0.2, 0.1, zoom))
}

@Test func glideProjectionIsIndependentOfStageAndCards() {
  for size in phones {
    let base = FlightLayout(size: size, stage: .explore, card: .none, largeText: false)
    for follow in [true, false] {
      let reference = view(base, follow: follow)
      #expect(reference.size == size)
      #expect(reference.centre == (follow ? drone : World(0, 1, 0)))
      #expect(reference != view(base, follow: follow, zoom: 2))
      for layout in layouts(size) {
        #expect(view(layout, follow: follow) == reference)
      }
    }
  }
}

@Test func glideFollowClearsEveryCard() {
  for size in phones {
    for layout in layouts(size) {
      let camera = view(layout, follow: true, zoom: 2)
      let p = camera.project(drone)
      #expect(p.x == size.width / 2)
      #expect(p.y > size.height * 0.24)
      // Include the rotor guards at maximum magnification on supported phones.
      let radius = 0.26 * CGFloat(camera.sampleScale)
      #expect(p.y + radius < layout.slot.minY)
    }
  }
}

@Test func glideStopIsFixedAndIsolated() {
  for size in phones {
    let all = layouts(size)
    let stop = all[0].stop
    for layout in all {
      #expect(layout.stop == stop)
      #expect(stop.maxY <= size.height - layout.bottomInset)
      #expect(stop.midX == size.width / 2)
      for button in [layout.pause, layout.home] {
        #expect(stop.minY - button.maxY >= 24)
        #expect(stop.height > button.height && stop.width > button.width)
        #expect(button.width >= 44 && button.height >= 44)
        #expect(button.minY > layout.slot.maxY)
      }
      #expect(layout.pause.maxX < layout.home.minX)
      #expect(layout.viewWidth >= 44 && layout.viewHeight >= 44)
      #expect(layout.cameraSize.width >= 44 && layout.cameraSize.height >= 44)
      #expect(layout.answerWidth >= 44 && layout.answerHeight >= 44)
    }
  }
}

@Test func glideArrowOnlyForAnEntirelyOffscreenArea() throws {
  let layout = FlightLayout(size: phones[1], stage: .explore, card: .offer, largeText: true)
  func box(_ x: Double, _ y: Double, _ w: Double = 20, _ h: Double = 20) -> [CGPoint] {
    [CGPoint(x: x, y: y), CGPoint(x: x+w, y: y),
      CGPoint(x: x+w, y: y+h), CGPoint(x: x, y: y+h)]
  }
  for ring in [box(55, 65), box(365, 20), box(375, 70), box(-10, 20, 400),
    box(-10, -10, 400, 700)] {
    #expect(layout.arrow(to: ring) == nil)
  }
  for ring in [box(-60, 110), box(500, 130), box(120, -50), box(75, 800), box(440, -80)] {
    let arrow = try #require(layout.arrow(to: ring))
    let p = arrow.point
    let edge = min(p.x, p.y, layout.size.width - p.x, layout.slot.minY - p.y)
    #expect((17...19).contains(edge))
    // A ray from the arrow in its displayed direction must hit the actual rectangle.
    let centre = CGPoint(x: ring[0].x + 10, y: ring[0].y + 10)
    let dx = Double(centre.x - p.x), dy = Double(centre.y - p.y)
    let x = cos(arrow.radians), y = sin(arrow.radians)
    #expect(dx * x + dy * y > 0)
    #expect(abs(dx * y - dy * x) <= 10 * (abs(x) + abs(y)) + 0.01)
  }
}

@Test func glideLossKeepsOnlyTheLastSeenPosition() throws {
  let order = FlightOrder(FlightWish(phase: .explore), space: OpenSpace(), home: .seconds(20))
  let way = try #require(WayAhead(ScanProgress(secondsLeft: 260, path: [.zero]), order, time: 1))
  let flying = FlightPosition(stage: .explore, point: drone, previous: nil, ahead: way)
  #expect(flying.live == drone && flying.lastSeen == nil && flying.ahead == way)
  for stage in [DroneStage.lost, .reconnecting, .unresolved] {
    let lost = FlightPosition(stage: stage, point: .zero, previous: flying.live, ahead: way)
    #expect(lost.live == nil && lost.ahead == nil)
    #expect(lost.lastSeen == drone && lost.focus == flying.focus)
  }
  let missing = FlightPosition(stage: .explore, point: nil, previous: drone, ahead: way)
  #expect(missing.lost && missing.lastSeen == drone && missing.ahead == nil)
  let unknown = FlightPosition(stage: .lost, point: nil, previous: nil, ahead: nil)
  #expect(unknown.focus == nil && unknown.lastSeen == nil)
}

@Test func glideUsesOnlyKnownTimeAndUniqueAreaNames() {
  #expect(flightTime(nil) == nil)
  #expect(flightTime(248) == "4 min left")
  #expect(flightTime(29) == "29 sec left")
  let area = Area(AreaProposal(id: "a", name: "Tables", source: .drawn,
    outline: [[0, 0], [2, 0], [2, 2], [0, 2]], error: 0.1, floor: 0, ceiling: 2))
  #expect(MissionDisplay.areaName(at: [1, 1, 1], in: [area]) == "Tables")
  #expect(MissionDisplay.areaName(at: [1, 1, 1], in: [area, area]) == nil)
  for p in [World(0.05, 1, 1), World(1, 3, 1), World(1, 1, -1)] {
    #expect(MissionDisplay.areaName(at: p, in: [area]) == nil)
  }
}

#if DEBUG
  @Test func glideRehearsalCanPauseOnTheWayHome() {
    var demo = DroneWalkthrough()
    demo.action()
    demo.advance(4.3)
    for _ in 0..<3 {
      demo.action()
      demo.advance(2)
    }
    demo.action()
    for _ in 0..<3 { demo.advance(2) }
    demo.flow.pause()
    demo.advance(8)
    #expect(demo.flow.stage == .paused)
    demo.comeHome()
    #expect(demo.flow.stage == .home && demo.flow.mayPause && !demo.flow.mayComeHome)
    demo.flow.pause()
    demo.advance(3)
    #expect(demo.flow.stage == .paused && demo.clear == nil)
    demo.flow.carryOn()
    demo.advance(2)
    #expect(demo.flow.stage == .home && demo.clear != nil)
  }
#endif
