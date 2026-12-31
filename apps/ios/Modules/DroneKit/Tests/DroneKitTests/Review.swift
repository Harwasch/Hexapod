import Testing
@testable import DroneKit

@Test func reviewBlindDescent() {
  var f = Fixture()
  f.prime()
  f.space.distance = 0
  #expect(f.step(0,.stop).sticks == .neutral)
  for i in 1...2 { _ = f.step(Double(i)) }
  #expect(f.step(3).action != .forceLand)
}
@Test func reviewJumpHeading() {
  var f = Fixture()
  f.prime()
  f.telemetry.attitude = .zero
  #expect(f.step(1).sticks.forward > 0)
  f.pose.body?.rotation = SIMD4(0,1,0,0)
  #expect(f.step(1.05).sticks == .neutral)
}
@Test func reviewFrozenBattery() {
  var f = Fixture()
  f.prime(launch: false)
  f.telemetry = Telemetry(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  #expect(f.step(0,.takeOff).action == .takeOff)
  f.telemetry.flight = .flying
  f.telemetry.motorsOn = true
  f.telemetry.height = 1
  f.pose.body?.position.y = 1
  var last = f.step(1)
  for i in 2...201 { last = f.step(Double(i)) }
  #expect(last.landing)
}
@Test func reviewBlockedReturn() {
  var f = Fixture()
  f.prime()
  f.space.distance = 0
  f.telemetry.batteryPercent = 25
  f.budget = 40
  _ = f.step(0)
  #expect(f.step(12).landing)
}
@Test func reviewSpeedUnits() {
  var profile = testProfile
  profile.fullStick = .init(right: 2, up: 1, forward: 2, turn: 1, braking: 0.6, takeOffExcursion: 1.2)
  var f = Fixture(core: testCore(profile))
  f.prime()
  #expect(f.step(1).sticks.forward * 2 <= 0.5)
}
@Test func reviewAltitude() {
  var f = Fixture()
  f.prime()
  f.telemetry.height = 0
  _ = f.step(0)
  f.telemetry.height = 2.1
  f.wish.velocity = SIMD3(0,0.5,0)
  #expect(f.step(0.05).sticks == .neutral)
}
@Test func reviewDelayedGround() {
  var f = Fixture()
  f.prime()
  _ = f.step(0)
  f.telemetry = Telemetry(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  #expect(!f.step(0.05).landed)
}
@Test func reviewCriticalPower() {
  var obs = Observations()
  let power = DUML(from:3, to:2, seq:1, flags:0,set:3,id:85,body:[0,0,0,0,0,0,0,0,90,0])
  var critical = power
  critical.body[0] = 8
  var fc = Bytes(repeating:0,count:85)
  fc[32] = 12
  let m = DUML(from:3,to:14,seq:2,flags:0,set:3,id:67,body:fc)
  _ = obs.receive(power,at:0)
  _ = obs.receive(m,at:0.01)
  _ = obs.receive(critical,at:0.02)
  let input = StickInput(sticks: .init(right:1,up:0,forward:0,turn:0),time:0.01)
  #expect(input.value(at:0.04,telemetry:obs.fresh(0.04),profile:testProfile,landing:false) == .neutral)
}
@Test func reviewStaleWhileTurning() {
  var f = Fixture()
  f.prime()
  f.wish.velocity = SIMD3(0,0,-0.42)
  f.wish.turn = 1
  _ = f.step(0)
  f.telemetry.attitude = SIMD3(0,0.5,0)
  #expect(f.step(0.5, at:0).sticks == .neutral)
}
@Test func reviewWeakThreshold() {
  var f = Fixture()
  f.pose.state = .weak
  f.pose.confidence = 0.15
  f.telemetry = Telemetry(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  #expect(f.step(0,.takeOff).action != .takeOff)
}
@Test func reviewSameArrival() {
  var obs = Observations()
  var fc = Bytes(repeating:0,count:85)
  fc[32] = 12
  var m = DUML(from:3,to:14,seq:2,flags:0,set:3,id:67,body:fc)
  _ = obs.receive(m,at:0.01)
  m.body[30] = 12
  _ = obs.receive(m,at:0.01)
  #expect(obs.latest?.flight == .landing)
}
@Test func reviewRouteTime() {
  var f = Fixture()
  f.prime()
  f.budget = nil // Omitted phone route is explicitly noKnownWayHome.
  f.telemetry.batteryPercent = 30
  var g = f
  g.budget = 35
  #expect(g.step(0).action == .land)
  let held = f.step(0)
  #expect(held.reason == .noWayHome && held.sticks == .neutral && held.action == .none)
  #expect(f.step(18).action == .land) // 40 s reserve + 2 s direct return
}
@Test func reviewUnexpectedAirborne() {
  var f = Fixture()
  #expect(f.step(0).sticks == .neutral)
}
@Test func reviewCorner() {
  struct Corner: FreeSpace {
    var ceiling: Double? { 10 }
    // A block extends down from the ceiling into the x+, -z quadrant.
    func freeTravel(from p: SIMD3<Double>, along v: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
      if v.x <= 0 || v.z >= 0 { return limit }
      return min(limit, max(0, (0.26 - h.x) / v.x, (0.26 - h.z) / -v.z))
    }
  }
  var f = Fixture()
  f.prime()
  f.telemetry.receivedAt = 1
  f.pose.time = 1
  f.telemetry.velocity = SIMD3(0.5,0,0)
  f.wish.velocity = SIMD3(0,0,-0.5)
  #expect(f.core.step(now: 1,wish:f.wish,pose:f.pose,telemetry:f.telemetry,pictureAt:1,space:Corner(),appAt:1,returnSeconds:0).sticks == .neutral)
}
@Test func reviewPhoneSEI() throws {
  let prefix: Bytes = [0,0,0,1]
  func nal(_ type: UInt8, _ count: Int) -> Bytes {
    prefix + [type * 2, 1, 128] + Bytes(repeating: 42, count: count)
  }
  let headers = nal(32, 20) + nal(33, 24) + nal(34, 5)
  let sei = prefix + [78,1,5,6,0,0,1,64,1,128]
  var parser = HEVC()
  let picture = headers + sei + nal(19,33)
  let output = parser.ingest(picture + nal(1,12), arrival:1)
  let unit = try #require(output.first)
  let sample = try #require(HEVCSample(unit.annexB))
  #expect(sample.parameters[32]?.count == 23)
}
@Test func reviewStopBeforeTakeOff() {
  var f = Fixture()
  f.telemetry = Telemetry(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  _ = f.step(0,.stop)
  #expect(f.step(0.1,.takeOff).action != .takeOff)
}
@Test func reviewNumbers() {
  var seq = SequenceNumbers(current:0xfffd)
  #expect(seq.next() == 0xfffe)
  #expect(seq.next() == 0x8000)
}
@Test func reviewReorderedLandingMotion() {
  // Pure in-memory delivery, with the later motion already queued when the gap closes.
  var window = ReceiveWindow(0)
  func report(_ slot: UInt16,_ landing: Bool) -> Bytes {
    var b = Bytes(repeating:0,count:20)
    b[4] = UInt8(slot*8)
    b[10] = 16
    var fc = Bytes(repeating:0,count:85)
    fc[30] = landing ? 12 : 6
    fc[32] = 12
    return b + DUML(from:3,to:14,seq:slot,flags:0,set:3,id:67,body:fc).encode()
  }
  var obs = Observations()
  #expect(window.receive(report(2,true),now:1).isEmpty)
  let deliveries = window.receive(report(1,false),now:1.1)
  #expect(deliveries.count == 2)
  for d in deliveries {
    if let m = DUML.decode(d.bytes) { _ = obs.receive(m, at:d.arrival) }
  }
  #expect(obs.latest?.flight == .landing)
}
@Test func reviewOccludedLanding() {
  var f = Fixture()
  f.prime()
  f.wish = .init(phase:.land)
  f.space.distance = 0
  #expect(f.step(1).action != .land)
}
@Test func reviewLateStop() {
  var f = Fixture()
  f.prime(launch: false)
  f.telemetry = Telemetry(receivedAt:0,flight:.grounded,motorsOn:false,batteryPercent:90,height:0,velocity:.zero,attitude:.zero)
  #expect(f.step(0,.takeOff).action == .takeOff)
  #expect(f.step(0.05,.stop).action == .land)
  f.telemetry.flight = .flying
  f.telemetry.motorsOn = true
  #expect(f.step(0.1).sticks == .neutral)
  #expect(f.step(1.2).action == .land)
}
