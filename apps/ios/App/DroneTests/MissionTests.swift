import DroneKit
import Foundation
import Synchronization
import Testing

@testable import DroneSupport

private struct OpenSpace: FreeSpace {
  func freeTravel(from: World, along: World, halfExtents: World, limit: Double) -> Double { limit }
}

private actor Rig: Drone, DroneTracking, DroneExploring, DroneDecoder, MissionGuard, DronePreview {
  nonisolated let profile: DroneProfile
  private(set) var stops = 0, lands = 0, steers = 0, launches = 0, previews = 0
  private(set) var resume: Data?
  private(set) var recording = false
  private var ack: CheckedContinuation<Void, Never>?
  private var blocked: CheckedContinuation<Void, Never>?
  private(set) var blockedFrame = false
  init(real: Bool = false) {
    var p = testProfile
    p.simulated = !real
    profile = p
  }
  func connect() async -> AsyncStream<DroneEvent> { AsyncStream { $0.finish() } }
  func disconnect() {}
  func takeOff() { Issue.record("Bypassed guard") }
  func forceLand() { Issue.record("Bypassed guard") }
  func setSticks(_ sticks: Sticks) { Issue.record("Bypassed guard") }
  func setGimbal(pitch: Double) {}
  func setRecording(_ on: Bool) { recording = on }
  func observe(_ sample: Telemetry) {}
  func stop() { stops += 1 }
  func land() { lands += 1 }
  func steer(_ wish: FlightWish, pose: PoseEstimate, at: Double, space: any FreeSpace) {
    steers += 1
  }
  func launch() async {
    launches += 1
    await withCheckedContinuation { ack = $0 }
  }
  func release() {
    ack?.resume()
    ack = nil
    blocked?.resume()
    blocked = nil
  }
  func begin(scan: SpinScan, profile: DroneProfile) {}
  func track(_ frame: CameraFrame, telemetry: Telemetry?) async -> PoseEstimate {
    if frame.time > 1 {
      blockedFrame = true
      await withCheckedContinuation { blocked = $0 }
    }
    return estimate(frame.time)
  }
  func takeDepth() -> DepthView? { nil }
  func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) {
    self.resume = resume
  }
  func observe(_ depth: DepthView) {}
  func wish(pose: PoseEstimate, telemetry: Telemetry, now: Double) -> FlightWish {
    FlightWish(phase: .turn)
  }
  func freeSpace() -> any FreeSpace { OpenSpace() }
  func progress() -> ScanProgress { ScanProgress(coverage: 0.4) }
  func saved() -> Data { Data([7]) }
  func decode(_ unit: VideoUnit, lens: Lens) -> CameraFrame? {
    CameraFrame(time: unit.receivedAt, width: 1, height: 1, luma: [10], lens: lens)
  }
  func send(
    frame: CameraFrame, depth: DepthView?, pose: PoseEstimate, telemetry: Telemetry, leg: Int
  ) { previews += 1 }
}

private func unit(_ time: Double) -> DroneEvent {
  .video(VideoUnit(codec: .hevc, receivedAt: time, keyframe: true, annexB: Data([1])))
}

private func eventually(_ check: () async -> Bool) async throws {
  for _ in 0..<100 {
    if await check() { return }
    try await Task.sleep(for: .milliseconds(5))
  }
  Issue.record("Timed out")
}

private final class FakeClock: Sendable { let now = Mutex(1.0) }

private func rigMission(_ rig: Rig, flow: DroneFlow? = nil, time: FakeClock = FakeClock())
  async throws -> DroneMission
{
  var initial = flow ?? DroneFlow()
  initial.start()
  initial.mapped()
  initial.pair()
  let mission = DroneMission(
    aircraft: rig, tracking: rig, explorer: rig, decoder: rig, preview: rig,
    flow: initial, clock: { time.now.withLock { $0 } }, guardFactory: { _ in rig })
  await mission.receive(.link(.ready))
  let room = try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
  try await mission.place(scan: room.scan(launch: testPose), space: room.space)
  await mission.receive(.telemetry(sample(1)))
  await mission.receive(unit(1))
  try await eventually { await rig.steers == 1 }
  return mission
}

@Test func immediateStopDuringStalls() async throws {
  let rig = Rig()
  let time = FakeClock()
  let mission = try await rigMission(rig, time: time)
  let ack = Task { await mission.slide(1) }
  try await eventually { await rig.launches == 1 }
  time.now.withLock { $0 = 1.4 }
  await mission.receive(.telemetry(sample(1.1, .flying)))
  await mission.receive(unit(1.2))
  try await eventually { await rig.blockedFrame }
  mission.stop()
  try await eventually { await rig.stops == 1 }
  mission.stop(background: true)
  try await eventually { await rig.lands == 1 }
  await mission.receive(.telemetry(sample(1.3, .landing)))
  await mission.receive(.telemetry(sample(1.4)))
  await rig.release()
  _ = await ack.value
  var iterator = mission.displays.makeAsyncIterator()
  let landed = await iterator.next()?.display
  #expect(landed?.flow.stage == .swap)
  #expect(landed?.checkpoint == Data([7]))
  #expect(await rig.steers == 1)
  var next = try #require(landed?.flow)
  next.swap(Data([7]))
  try await mission.close()
  let second = Rig()
  _ = try await rigMission(second, flow: next, time: time)
  #expect(await second.resume == Data([7]))
}

@Test func unprovenRealModelCannotLaunch() async throws {
  let rig = Rig(real: true)
  let mission = try await rigMission(rig)
  await mission.receive(unit(.nan))
  await mission.receive(unit(0.95))
  #expect(await mission.slide(1) == false)
  #expect(await rig.launches == 0)
  #expect(await rig.steers == 1)
}
