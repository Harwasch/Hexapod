import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import Sortie

@Test func surveyPathsReturnAndStayAboveTheRanch() throws {
  var shapes = Set<String>()
  for seed in 1...20 {
    let world = try Site("ranch", seed: UInt64(seed)).world
    let route = SurveyRoute(world)
    shapes.insert(route.shape)
    #expect(route.point(0).position == world.launch.position)
    #expect((route.point(719.9).position - world.launch.position).norm < 1e-8)
    for i in 0..<4 {
      let delta = route.corners[i] - route.corners[(i + 1) % 4]
      #expect((30...60).contains(hypot(delta.x, delta.y)))
    }
    var minimum = Double.infinity
    var speed = 0.0
    var last = route.point(7.9).position
    for i in 80...6960 {
      let p = route.point(Double(i) * 0.1).position
      speed = max(speed, (p - last).norm * 10)
      minimum = min(
        minimum, world.clearance(at: p, halfExtents: SimulatedWorld.profile.halfExtents))
      last = p
    }
    #expect(minimum > 0)
    #expect(speed < SimulatedWorld.profile.speedCap)
  }
  #expect(shapes.count == 3)
}

@Test func delayedWeakPoseIsNotTheNextImagesReceiptTime() throws {
  let route = SurveyRoute(try Site("ranch", seed: 2).world)
  var readings = ScriptClock(route.world)
  var input = route.sample(83, readings: &readings)
  input.fix = DeliveryTime(time: 8.513)  // G's last lock, before this exposure
  var seed: UInt64 = 2
  var packet = LinkBudget(bytes: 31000, seed: &seed)
  packet.radio = 51
  packet.lost = 0
  input.link = packet
  let receipt = try #require(try input.receiptTime())
  #expect(abs(receipt - 8.631) < 1e-9)
  input.link?.radio = -1
  #expect(throws: DroneFailure.self) { try input.receiptTime() }
  input.fix = nil
  #expect(try input.receiptTime() == nil)
}

@Test func satelliteErrorsPersistAndScreenedFixesDropInBursts() throws {
  let world = try Site("ranch", seed: 7).world
  let open = P(0, 3, 0)
  let barn = P(21, 2, 30.5)
  let tree = try #require(world.boxes.dropFirst().first { $0.finish == .turf })
  #expect(SatelliteReceiver.obstruction(at: open, in: world) == 0)
  #expect(SatelliteReceiver.obstruction(at: (tree.low + tree.high) * 0.5, in: world) == 1)
  var a = try SatelliteReceiver(world)
  var b = try SatelliteReceiver(world)
  var blocked = try SatelliteReceiver(world)
  var last: P?
  var power = 0.0
  var difference = 0.0
  var missing = 0
  var screened = 0
  var burst = false
  var lost = false
  for i in 0..<3000 {
    let time = Double(i) / 5
    let packet = try a.sample(at: open, time: time, world: world)
    let repeatPacket = try b.sample(at: open, time: time, world: world)
    #expect(packet == repeatPacket)
    let other = try blocked.sample(at: barn, time: time, world: world)
    #expect(other.horizontalError > packet.horizontalError)
    if other.measurement == nil { screened += 1 }
    guard let fix = Telemetry(receivedAt: time, flight: .flying).satelliteFix(packet) else {
      missing += 1
      burst = burst || lost
      lost = true
      last = nil
      continue
    }
    lost = false
    #expect(Telemetry(receivedAt: time + 0.1, flight: .flying).satelliteFix(packet) == nil)
    let pos = try #require(a.tie.locate(fix)).position
    power += (pos - open).norm
    if let last { difference += (pos - last).norm }
    last = pos
  }
  #expect(burst && missing > 0 && screened > missing)
  #expect(power > 0 && difference < power)
  #expect(throws: DroneFailure.self) { try a.sample(at: open, time: 5, world: world) }
  #expect(throws: DroneFailure.self) { try a.sample(at: open, time: .nan, world: world) }
  #expect(throws: DroneFailure.self) { try a.sample(at: [.nan, 0, 0], time: 601, world: world) }
}

@Test func surveyMotionIsDelayedAndQuantizedEvenOnAPrescribedLeg() throws {
  let route = SurveyRoute(try Site("ranch", seed: 4).world)
  var measured = ScriptClock(route.world, mode: .realistic)
  var ideal = ScriptClock(route.world, mode: .perfect)
  for i in 190...240 {
    let r = route.sample(i, readings: &measured)
    let t = route.sample(i, readings: &ideal)
    let v = r.rawTelemetry
    #expect(v.receivedAt < r.time)
    #expect(v.velocity != t.rawTelemetry.velocity)
    #expect(v.height != t.rawTelemetry.height)
    #expect(v.attitude != t.rawTelemetry.attitude)
    let h = try #require(v.height) * 10
    #expect(abs(h - h.rounded()) < 1e-8)
  }
}

@Test func straightFixtureRepeatsAnUnmarkedHundredMetreLeg() throws {
  let scene = try Site("straight", seed: 8).world
  let route = SurveyRoute(scene)
  #expect(route.duration == 170 && route.shape == "straight")
  #expect(scene.boxes == SimulatedWorld(pastureSeed: 8).boxes)
  #expect(scene.boxes != SimulatedWorld(pastureSeed: 9).boxes)
  #expect(scene.boxes.contains { $0.finish == .stone })
  #expect(scene.boxes[0].finish == .turf)
  #expect(abs(route.point(82).position.z - scene.launch.position.z + 100) < 1e-8)
  #expect(route.point(170).position == scene.launch.position)
  let p = route.point(43).camera
  #expect(
    scene.render(camera: p).picture == SimulatedWorld(pastureSeed: 8).render(camera: p).picture)
  var peak = 0.0
  for i in 1...1700 {
    let t = Double(i) / 10
    peak = max(peak, (route.point(t).position - route.point(t - 0.1).position).norm * 10)
  }
  #expect(peak < SimulatedWorld.profile.speedCap)
}
