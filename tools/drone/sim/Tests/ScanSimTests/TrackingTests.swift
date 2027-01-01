import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import ScanSim

private let residual = Residual(metres: 0.041, sigma: 0.08, confidence: 0.7, velocityError: 0.09)
private func model(camera: Bool) -> LossModel {
  let leaf = LossModel.Leaf(
    cameraRate: camera ? 1 : 0, usableRate: 1,
    visual: camera ? [residual] : [], coarse: camera ? [] : [residual])
  return LossModel(source: ["test fixture"], nodes: [.init(leaf: leaf)])
}

@Test func heldOutGateRejectsOptimismInEveryColumnAndExcessPessimism() {
  let actual = [0.75, 0.93, 0.025, 0.072]
  let spread = [0.04, 0.05, 0.01, 0.01]
  #expect(Metrics.passes(real: actual, predicted: actual, spread: spread))
  for i in 0..<4 {
    var other = actual
    other[i] += i < 2 ? 0.001 : -0.001
    #expect(!Metrics.passes(real: actual, predicted: other, spread: spread))
    other[i] = actual[i] + (i < 2 ? -0.1 : 0.1)
    #expect(!Metrics.passes(real: actual, predicted: other, spread: spread))
    other[i] = .nan
    #expect(!Metrics.passes(real: actual, predicted: other, spread: spread))
  }
}

@Test func empiricalFitKeepsTheReportedErrorAndDetectsCorruptTrees() throws {
  var fit = LossModel(source: ["test fixture"])
  let cases = (0..<160).map { i in
    var x = [Double](repeating: 0, count: Evidence.names.count)
    x[0] = Double(i)
    return Example(x: x, result: i < 80 ? .lost : Outcome(camera: true, residual: residual))
  }
  _ = fit.grow(cases)
  #expect(fit.valid)
  #expect(fit.leaf(cases[0].x)?.usableRate == 0)
  let leaf = try #require(fit.leaf(cases[159].x))
  #expect(leaf.cameraRate > 0 && leaf.cameraRate < 1)
  #expect(leaf.visual.allSatisfy { $0.sigma == residual.sigma })
  fit.nodes[0].left = 0
  #expect(!fit.valid && fit.leaf(cases[0].x) == nil)
}

@Test func predictionUsesExposureGeometryAndCausalFixHistory() throws {
  let w = SimulatedWorld(home: 1)
  var e = Evidence(world: w)
  let door = try #require(w.doorway)
  let p = door + P(0, 0, 1)
  let a = Observation(
    time: 1, delay: 0.1, camera: SimulatedWorld.pose(at: p, yaw: 0), velocity: .zero, glare: false)
  let b = Observation(
    time: 1.2, delay: 0.2,
    camera: SimulatedWorld.pose(at: door - P(0, 0, 1), yaw: 0.4, pitch: -0.2),
    velocity: P(0.4, 0, 0), glare: true, codecLoss: 1)
  let first = e.features(a, world: w)
  let x = try #require(first)
  e.accept()
  let second = e.features(b, world: w)
  let y = try #require(second)
  #expect(x.count == Evidence.names.count && y.count == x.count)
  #expect(x[13] == 0 && y[13] == 1)
  #expect(y[4] > x[4] && y[5] > 0 && y[6] > 0 && y[7] > 0)
  #expect(abs(y[17] - 1) < 0.0001)
  #expect(y[8] == 1 && y[9] == 0 && y[10] == 0.2 && y[11] == 1)
  #expect(abs(y[12] - 0.2) < 1e-6)
  #expect(e.features(a, world: w) == nil)
  var bad = b
  bad = Observation(time: 2, delay: .nan, camera: bad.camera, velocity: .zero, glare: false)
  #expect(e.features(bad, world: w) == nil)
  #expect(e.previous?.time == b.time)
}

@Test func erasedPicturesAndGpsCannotRefreshLandmarks() {
  let world = SimulatedWorld()
  var tracker = ModelTracker(world: world, model: model(camera: false))
  let frame = Observation(time: 1, delay: 0.1, camera: world.launch, velocity: .zero, glare: false)
  var aided = frame
  aided.aided = true
  let fix = tracker.predict(aided, world: world)
  #expect(!fix.camera && fix.residual != nil && tracker.evidence.lastGood == nil)
  #expect(tracker.predict(frame, world: world).residual == nil && tracker.pictures == 1)
  var visual = ModelTracker(world: world, model: model(camera: true))
  var erased = frame
  erased.codecLoss = 1
  #expect(visual.predict(erased, world: world).residual == nil && visual.evidence.lastGood == nil)
}

@Test func repeatedTicksCannotRerollAnExposure() async {
  let drone = SimulatedDrone(world: SimulatedWorld())
  _ = await drone.connect()
  exercise(await drone.advance(by: 0.4))
}

private func exercise(_ state: SimulationState) {
  var visual = ModelTracker(world: state.truth.world, model: model(camera: true))
  let a = visual.estimate(state)
  #expect(a.usableLock && a.camera != nil && a.error == residual.sigma)
  #expect(visual.estimate(state) == a && visual.pictures == 1)
  var coarse = ModelTracker(world: state.truth.world, model: model(camera: false))
  let b = coarse.estimate(state)
  #expect(b.source == .gps && b.camera == nil && b.positionBound(age: 0) >= 1.5)
  var legacy: any SimTracking = StandIn(survey: false)
  #expect(legacy.estimate(state).time == a.time)
}

@Test func linkedImportDoesNotFillPacketLossWithDirectLock() throws {
  let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: file) }
  let y = SimulatedWorld.profile.halfExtents.y
  let pose = #"{"position":[0,\#(y),0],"rotation":[0,0,0,1]}"#
  let direct = #"{"lock":true,"state":"locked","confidence":0.8}"#
  let line = """
    {"n":0,"time":1,"evaluated":1.1,"body":\(pose),"camera":\(pose),"glare":false,"decoded":true,"link":{"packets":12,"lost":1},"direct":\(direct)}
    """
  try Data(line.utf8).write(to: file)
  let spec = LinkedTrace(file: file.lastPathComponent, seed: 2, world: 1, heldOut: true)
  let trace = try Trace(linked: spec, root: file.deletingLastPathComponent())
  #expect(trace.frames.first?.0.codecLoss == 1 && trace.frames.first?.1.residual == nil)
  try Data(line.replacingOccurrences(of: "0.06", with: "0.050").utf8).write(to: file)
  #expect(throws: DroneFailure.self) {
    try Trace(linked: spec, root: file.deletingLastPathComponent())
  }
  try Data((line + "\n" + line).utf8).write(to: file)
  #expect(throws: DroneFailure.self) {
    try Trace(linked: spec, root: file.deletingLastPathComponent())
  }
}

@Test func bothExplorerTrackingModesSeeOnlyReceivedVelocity() async throws {
  for mode in [AircraftReadings.Mode.realistic, .missing] {
    let drone = SimulatedDrone(readings: mode)
    _ = await drone.connect()
    try await drone.takeOff()
    let state = await drone.advance(by: 1.13)
    let packet = try #require(await drone.controllerPacket)
    #expect(state.telemetry.receivedAt == packet.receivedAt)
    #expect(packet.sampledAt < packet.receivedAt && packet.receivedAt < state.now)
    let actual = try #require(state.video).velocity
    #expect(actual.y > 0)
    var fitted = ModelTracker(world: state.truth.world, model: model(camera: true))
    var legacy: any SimTracking = StandIn(survey: false)
    for pose in [fitted.estimate(state), legacy.estimate(state)] {
      #expect(pose.usableLock && pose.velocity == state.measuredVelocity)
      #expect(pose.velocity != actual)
      #expect((pose.velocity == nil) == (mode == .missing))
    }
  }
}
