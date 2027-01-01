import DroneKit
import DroneSimulated
import Foundation
import Testing

private func truth(_ time: Double) -> Telemetry {
  Telemetry(
    receivedAt: time, flight: .flying, motorsOn: true, batteryPercent: 73.36, height: 1.236,
    velocity: [0.462, 0.016, -1.287], attitude: [0.011, 0.348, -0.043],
    gimbalPitch: -0.431, recording: true)
}

@Test func aircraftReadingsUseWireAxesAndQuantizedAngles() throws {
  var air = AircraftReadings(seed: 18, mode: .realistic)
  var replay = air
  var last = 0.0
  var gaps = 0
  for i in 0..<600 {
    let t = Double(i) * 0.05
    let actual = truth(t)
    let reading = air.sample(actual)
    let repeated = replay.sample(actual)
    #expect(reading == repeated)
    if i == 0 { #expect(reading.flight == .unknown) }
    guard let v = reading.velocity, let a = reading.attitude else { continue }
    if reading.receivedAt == last { gaps += 1 }
    #expect(reading.receivedAt >= last && reading.receivedAt < t)
    last = reading.receivedAt
    let raw = try #require(air.packet)
    #expect(raw.receivedAt - raw.sampledAt >= 0.025)
    #expect(raw.motion.count == 85 && raw.gimbal.count == 50 && raw.power.count == 10)
    let values = [
      (v.x * cos(a.y) - v.z * sin(a.y)) * 10,
      (v.x * sin(a.y) + v.z * cos(a.y)) * 10, v.y * 10, reading.height! * 10,
      a.y * 1800 / .pi, a.x * 1800 / .pi, a.z * 1800 / .pi,
      reading.gimbalPitch! * 1800 / .pi, reading.batteryPercent!,
    ]
    #expect(values.allSatisfy { abs($0.rounded() - $0) < 1e-8 })
    #expect(v.x > 0 && v.z < 0 && v.y == 0)
    #expect(a != actual.attitude && v != actual.velocity && reading.height != actual.height)
    #expect(
      reading.batteryPercent != actual.batteryPercent && reading.gimbalPitch != actual.gimbalPitch)
  }
  #expect(last > 29 && gaps > 0)
}

@Test func aircraftReadingsDiscardBadInputsAndNeverRestampAnOldSource() throws {
  var air = AircraftReadings(seed: 23, mode: .realistic)
  for t in [Double.nan, .infinity, -1] { air.enqueue(truth(t)) }
  var bad = truth(1)
  bad.attitude?.y = .nan
  air.enqueue(bad)
  #expect(air.receive(at: 1).flight == .unknown)
  air.enqueue(truth(2))
  air.enqueue(truth(1.5))
  let v = air.receive(at: 3)
  #expect(v.sourceOrder == 1)
  #expect(air.receive(at: .nan) == v)
  #expect(air.receive(at: 3.5) == v)
  var late = false
  for i in 1...500 {
    let t = 4 + Double(i)
    air.enqueue(truth(t))
    air.receive(at: t + 0.5)
    if let raw = air.packet, raw.receivedAt - raw.sampledAt > 0.1 { late = true }
  }
  #expect(late)
}

@Test func aircraftReadingsAreSeededAndCanRemoveTheSpeedCue() {
  var scales = Set<Double>()
  for seed: UInt64 in 0..<50 {
    let room = AircraftReadings(seed: seed, mode: .realistic)
    let turf = AircraftReadings(seed: seed, scene: .grass, mode: .realistic)
    #expect(abs(room.speedScale - 1) <= 0.05)
    #expect(abs(turf.speedScale - 1) >= abs(room.speedScale - 1))
    scales.insert(room.speedScale)
  }
  #expect(scales.count == 50)
  for mode in AircraftReadings.Mode.allCases {
    var air = AircraftReadings(seed: 3, mode: mode)
    for i in 0..<10 { air.enqueue(truth(Double(i))) }
    let sample = air.receive(at: 10)
    #expect(sample.flight == .flying)
    switch mode {
    case .missing: #expect(sample.velocity == nil)
    case .zero: #expect(sample.velocity == .zero)
    case .wrong: #expect(sample.velocity!.z > 1)
    case .perfect: #expect(sample.velocity == truth(9).velocity && sample.receivedAt == 9)
    case .realistic: #expect(sample.velocity != truth(9).velocity)
    }
  }
}

@Test func aircraftReadingsReachTheVirtualGuardThroughTheDecoder() async throws {
  let drone = SimulatedDrone(readings: .realistic)
  _ = await drone.connect()
  try await drone.takeOff()
  let state = await drone.advance(by: 1.17)
  let packet = try #require(await drone.controllerPacket)
  #expect(state.telemetry.receivedAt == packet.receivedAt && packet.receivedAt <= state.now)
  #expect(packet.sampledAt < packet.receivedAt)
  #expect(
    state.telemetry.height != state.truth.body.position.y - state.truth.world.launch.position.y)
  #expect(state.telemetry.attitude?.y != 0)
}

@Test func phoneSpinDoesNotRegisterOrMeasureAtTruth() throws {
  let w = SimulatedWorld(home: 1, seed: 5)
  let p = SimulatedWorld.pose(at: [0, 1, 0], yaw: 0)
  let d = w.phoneDepth(camera: p, time: 2)
  #expect(d.camera.position != p.position && d.camera.rotation != p.rotation)
  let delta = d.camera.position - p.position
  let bound = try #require(d.positionBound)
  #expect((delta * delta).sum() < bound * bound)
  let original = w.depth(camera: p, width: 96, height: 54, time: 2)
  #expect(zip(d.metres, original.metres).contains { $0 > 0 && $0 != $1 })
  #expect(w.spinScan().keyframes.allSatisfy { ($0.depth.positionBound ?? 0) > 0 })
}

@Test func missingSpeedCannotReappearInSyntheticEstimates() async throws {
  let drone = SimulatedDrone(readings: .missing)
  _ = await drone.connect()
  try await drone.takeOff()
  let airborne = await drone.advance(by: 1.0)
  #expect(airborne.truth.velocity.y > 0)
  #expect(airborne.telemetry.velocity == nil)
  #expect(airborne.estimate().velocity == nil && airborne.estimate(survey: true).velocity == nil)
}

@Test func slowNonzeroDriftCanReadAsStationary() {
  var air = AircraftReadings(seed: 18, mode: .realistic)
  var t = truth(1)
  t.velocity = [0.005, 0, 0]
  air.enqueue(t)
  #expect(air.receive(at: 2).velocity == .zero)
}
