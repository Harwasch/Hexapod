import Foundation
import Testing
@testable import DroneKit

private func motion(_ body: Bytes, _ seq: UInt16 = 9) -> DUML {
  DUML(from: 3, to: 14, seq: seq, flags: 0, set: 3, id: 67, body: body)
}

@Test func telemetryNeedsIndependentFreshMotionAndPower() {
  var observations = Observations()
  var fc = Bytes(repeating: 0, count: 85)
  fc[32] = 12
  fc[18] = 10
  fc[28] = 132
  fc[29] = 3
  let first = observations.receive(motion(fc), at: 1)
  #expect(first?.batteryPercent == nil)
  #expect(first?.flight == .flying)
  #expect(first?.velocity?.x == -1)
  let battery = DUML(from: 3, to: 2, seq: 0, flags: 0, set: 3, id: 85,
    body: [32, 0, 0, 0, 0, 0, 0, 0, 13, 0])
  #expect(observations.receive(battery, at: 2)?.receivedAt == 1)
  #expect(observations.fresh(2) == nil)
  fc[30] = 12
  fc[37] = 20
  let second = observations.receive(motion(fc, 10), at: 2.1)
  #expect(second?.batteryPercent == 13)
  #expect(second?.batteryCritical == true)
  #expect(second?.landingReason != nil)
  #expect(second?.flight == .landing)
  fc[32] = 0
  #expect(observations.receive(motion(fc), at: 1.9) == nil)
  #expect(observations.receive(motion(fc, 11), at: 6)?.batteryPercent == nil)
  #expect(observations.latest?.flight == .unknown)
  _ = observations.receive(DUML(from: 7, to: 2, seq: 4, flags: 0, set: 36, id: 8,
    body: [0, 0, 1, 0, 2, 0, 1, 0, 10, 0]), at: 6)
  #expect(observations.ring != nil)
  #expect(observations.latest?.proximity == nil)
}

@Test func hostileBytesNeverGrantAuthority() {
  var seed: UInt64 = 0xd012beef
  func byte() -> UInt8 {
    seed = seed &* 6364136223846793005 &+ 1
    return UInt8(truncatingIfNeeded: seed >> 32)
  }
  var stream = DUMLStream()
  var video = HEVC()
  var wire = SWUDP()
  var observations = Observations()
  var service = Service(identity: testIdentity)
  var pair = Pairing(testIdentity)
  _ = wire.receive(wire.envelope(0, [1, 3, 0, 0, 2, 0, 0]), now: 0)
  for i in 0..<5000 {
    let length = Int(byte()) + (i % 25 == 0 ? 1300 : 0)
    var b = (0..<length).map { _ in byte() }
    if i % 3 == 0 { b = [0, 0, 1, byte(), 1, byte()] + b }
    _ = video.ingest(b, arrival: Double(i))
    _ = stream.ingest(b)
    _ = wire.receive(b, now: Double(i))
    _ = wire.receive(wire.envelope(UInt8(i % 4), b, seq: wire.anchor &+ 8), now: Double(i))
    let carrier = DUML(from: 0x27, to: 0xee, seq: 4, flags: 0, set: 81, id: 1, body: b)
    _ = service.handle(carrier, now: Double(i))
    _ = observations.receive(motion(b), at: Double(i))
    _ = try? pair.handle(DUML(from: 7, to: 2, seq: pair.request.seq, flags: 192, set: 7,
      id: 69, body: b))
  }
  #expect(!service.committed)
  #expect(pair.passphrase == nil)
  #expect(observations.latest?.batteryPercent == nil)
}

@Test func staleSticksAndAircraftLandingSuppressAllMotion() {
  let move = Sticks(right: 0.5, up: 1, forward: 0.3, turn: 0)
  let input = StickInput(sticks: move, time: 10)
  var sample = Telemetry(receivedAt: 10, flight: .flying, motorsOn: true, batteryPercent: 75)
  #expect(input.value(at: 10.249, telemetry: sample, profile: testProfile, landing: false) == move)
  #expect(input.value(at: 10.25, telemetry: sample, profile: testProfile, landing: false) == .neutral)
  #expect(input.value(at: 9.9, telemetry: sample, profile: testProfile, landing: false) == .neutral)
  #expect(input.value(at: 10, telemetry: sample, profile: testProfile, landing: true) == .neutral)
  sample.landingReason = "FC 20"
  #expect(input.value(at: 10, telemetry: sample, profile: testProfile, landing: false) == .neutral)
}

@Test func replayCannotRefreshOrReverseFlightEvidence() {
  var obs = Observations()
  var b = Bytes(repeating: 0, count: 85)
  b[32] = 12
  _ = obs.receive(motion(b, .max), at: 0)
  b[32] = 0
  #expect(obs.receive(motion(b, .max), at: 1) == nil)
  #expect(obs.latest?.flight == .flying)
  #expect(obs.fresh(1) == nil)
  b[30] = 12
  b[32] = 12
  #expect(obs.receive(motion(b, 0), at: 0)?.landingDemanded == true)
  b[30] = 6
  #expect(obs.receive(motion(b, 1), at: 0.1)?.landingDemanded == true)
  #expect(obs.latest?.sourceOrder == 3)
}

@Test func criticalPowerOutlivesMissingMotionAndConflictingLevels() {
  var obs = Observations()
  func power(_ seq: UInt16, _ flag: UInt8, _ percent: UInt8) -> DUML {
    DUML(from: 3, to: 2, seq: seq, flags: 0, set: 3, id: 85,
      body: [flag, 0, 0, 0, 0, 0, 0, 0, percent, 0])
  }
  #expect(obs.receive(power(2, 8, 12), at: 1)?.batteryCritical == true)
  _ = obs.receive(power(1, 0, 90), at: 1.1)
  _ = obs.receive(power(3, 0, 99), at: 1.2)
  let t = obs.receive(motion(Bytes(repeating: 0, count: 85)), at: 1.3)
  #expect(t?.batteryCritical == true)
  #expect(t?.batteryPercent == 12)
  #expect(obs.receive(power(4, 8, 10), at: 2)?.receivedAt == 1.3)
  #expect(obs.fresh(2) == nil)
}

@Test func exactConfirmationSignalCannotRefreshMotion() {
  var obs = Observations()
  var fc = Bytes(repeating: 0, count: 85)
  fc[30] = 12
  fc[32] = 12
  _ = obs.receive(motion(fc), at: 1)
  let flag = DUML(from: 3, to: 14, seq: 1, flags: 0, set: 3, id: 0x53, body: [32, 0, 0, 0])
  let t = obs.receive(flag, at: 1.2)
  #expect(t?.confirmationRequestedAt == 1.2)
  #expect(t?.receivedAt == 1)
  #expect(obs.receive(flag, at: 2) == nil)
  #expect(obs.fresh(2) == nil)
  #expect(DUML.action(.confirmLanding, 1).body == [0x1e])
}

@Test func emptyReconnectCannotRollBackSourceOrder() {
  var obs = Observations()
  let report = motion(Bytes(repeating: 0, count: 85))
  #expect(obs.receive(report, at: 1)?.sourceOrder == 1)
  obs = Observations(order: obs.order)
  obs = Observations(order: obs.order)
  #expect(obs.receive(report, at: 3)?.sourceOrder == 2)
}
