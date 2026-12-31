import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func aSingleEmptySearchIsNotCompletion() {
  var search = StationSearch()
  #expect(!search.widened)
  #expect(!search.missed(at: 7))
  #expect(!search.ready(at: 8))
  #expect(!search.ready(at: .nan))
  #expect(search.ready(at: 10))
  #expect(search.widened)
  #expect(!search.missed(at: 37))  // Time without pictures does not buy retries.
  for i in 1...5 { #expect(!search.missed(at: 37 + Double(i * 3))) }
  #expect(search.missed(at: 55))
}

@Test func fullBatteryNeverLatchesLandOnStationStallsOrWeakPictures() async throws {
  let explorer = DroneExplorer()
  let world = SimulatedWorld(home: 1, seed: 6)
  try await explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: Point(0, 1.26, 0), yaw: 0)
  for i in 0...480 {
    let t = Double(i) / 10
    let pose = PoseEstimate(
      time: t, state: .locked, body: body, camera: body, velocity: .zero,
      error: 0.02, confidence: i > 60 && i < 115 ? 0.68 : 0.92)
    let telemetry = Telemetry(
      receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: 91,
      velocity: .zero, gimbalPitch: 0)
    let wish = await explorer.wish(pose: pose, telemetry: telemetry, now: t)
    #expect(wish.phase != .land && wish.phase != .goHome)
  }
  let pending = await explorer.awaitingGuardLanding
  #expect(!pending)
}

@Test func aClosedLaunchHeightCanStillHaveAProvedApproachAndAlignment() throws {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let h = Point(0.24, 0.20, 0.24)
  let home = Point(0, 1.26, 0)
  let far = Point(1.2, 1.62, 0)
  let near = Point(0.32, 1.62, 0)
  let above = Point(0, 1.62, 0)
  map.pad.insert(Key(world.launch.position).column)
  for x: Int32 in -3...12 {
    for z: Int32 in -3...3 {
      for y: Int32 in 8...13 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(!map.clear(far, home, h))
  let revised = map.approachRoute(from: far, home: home, box: h)
  #expect(revised == [above])
  let command = try #require(map.alignPad(from: near, home: home, box: h))
  #expect(command.phase == .goHome && command.velocity.x < 0 && command.velocity.length <= 0.16)
  #expect(command.turn == 0)
  #expect(map.alignPad(from: above, home: home, box: h) == nil)
  #expect(map.alignPad(from: far, home: home, box: h) == nil)
  #expect(map.alignPad(from: near, home: home, box: Point(repeating: .nan)) == nil)
  map.mark(Key(above), solid: true)
  #expect(map.approachRoute(from: far, home: home, box: h).isEmpty)
  #expect(map.alignPad(from: near, home: home, box: h) == nil)
}

@Test func footprintReasonsDistinguishMissingSparseImpreciseAndOldReturns() {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  map.observation = 3
  let p = Point(0.08, 1.26, 0.08)
  let box = Point(repeating: 0.22)
  #expect(map.checkShaft(at: p, halfExtents: box).reason == "stationary box")
  for x: Int32 in -2...2 {
    for z: Int32 in -2...2 {
      for y: Int32 in 1...12 { map.mark(Key(x, y, z), solid: false) }
      let k = Key(x, 0, z)
      map.terrain[k] = 0
      var support = Support(seen: 3)
      support.add(0, sigma: 0.02)
      support.add(0, sigma: 0.02)
      map.support[k] = support
    }
  }
  let corner = Key(-1, 0, -1)
  map.support[corner] = nil
  #expect(map.checkShaft(at: p, halfExtents: box).reason == "missing range")
  var sample = Support(seen: 2)
  sample.add(0, sigma: 0.03)
  map.support[corner] = sample
  #expect(map.checkShaft(at: p, halfExtents: box).reason == "second range")
  sample.add(0, sigma: 0.03)
  map.support[corner] = sample
  #expect(map.checkShaft(at: p, halfExtents: box).reason == "range older than 0.4 s")
  sample.error = 0.06
  map.support[corner] = sample
  #expect(map.checkShaft(at: p, halfExtents: box).reason == "range error over 5 cm")
  #expect(map.landingShaft(at: p, halfExtents: box) == .unknown)
}
