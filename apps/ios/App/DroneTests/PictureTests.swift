import DroneKit
import DroneMission
import Foundation
import Synchronization
import Testing

@testable import DroneSupport

/// Keeps what it was given. A picture whose forerunner is missing comes out as nothing.
private actor Stream: DroneDecoder, DroneTracking {
  private(set) var decoded = [Double](), broken = 0
  private(set) var tracked = [(picture: Double, report: Double?)]()
  private var last = 0
  private var held: CheckedContinuation<Void, Never>?
  private var slow = false
  var waiting: Bool { held != nil }
  var pictures: [Double] { tracked.map(\.picture) }
  var reports: [Double?] { tracked.map(\.report) }

  func decode(_ unit: VideoUnit, lens: Lens) -> DecodedPicture? {
    let n = Int(unit.annexB[0])
    guard unit.keyframe || n == last + 1 else {
      broken += 1
      return nil
    }
    last = n
    decoded.append(unit.receivedAt)
    return DecodedPicture(
      CameraFrame(time: unit.receivedAt, width: 1, height: 1, luma: [UInt8(n)], lens: lens))
  }
  func begin(scan: SpinScan, profile: DroneProfile) {}
  func track(_ frame: CameraFrame, telemetry: Telemetry?) async -> PoseEstimate {
    tracked.append((frame.time, telemetry?.receivedAt))
    if slow { await withCheckedContinuation { held = $0 } }
    return PoseEstimate(time: frame.time, state: .lost)
  }
  func takeDepth() -> DepthView? { nil }
  func stall() { slow = true }
  func go() {
    slow = false
    held?.resume()
    held = nil
  }
}

private final class Hand: Sendable { let now = Mutex(1.0) }

private func placed(_ stream: Stream, _ hand: Hand) async throws -> DroneMission {
  var flow = DroneFlow()
  flow.start()
  flow.mapped()
  flow.pair()
  let drone = Aircraft(TestClock())
  let mission = DroneMission(
    aircraft: drone, tracking: stream, explorer: drone, decoder: stream, flow: flow,
    journal: temporaryJournal(), ceiling: 3, clock: { hand.now.withLock { $0 } })
  await mission.receive(.link(.ready))
  let room = try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
  try await mission.place(
    scan: room.scan(launch: testPose), space: room.space, plan: FlightPlan(.room(room)))
  return mission
}

private func picture(_ n: Int, _ time: Double, key: Bool = false) -> DroneEvent {
  .video(VideoUnit(codec: .hevc, receivedAt: time, keyframe: key, annexB: Data([UInt8(n)])))
}

@Test func aBusyTrackerCostsTheDecoderNoPicture() async throws {
  let stream = Stream()
  let hand = Hand()
  let mission = try await placed(stream, hand)
  await stream.stall()
  await mission.receive(.telemetry(sample(1)))
  await mission.receive(picture(1, 1, key: true))
  try await eventually { await stream.waiting }
  hand.now.withLock { $0 = 1.2 }
  await mission.receive(.telemetry(sample(1.1)))
  for n in 2...6 { await mission.receive(picture(n, 1 + Double(n) * 0.03)) }
  try await eventually { await stream.decoded.count == 6 }
  #expect(await stream.pictures == [1])
  await stream.go()
  try await eventually { await stream.tracked.count == 2 }
  #expect(await stream.pictures == [1, 1.18])
  #expect(await stream.broken == 0)
  try await mission.close()
}

@Test func aPictureGetsTheReportFromBeforeIt() async throws {
  let stream = Stream()
  let hand = Hand()
  let mission = try await placed(stream, hand)
  hand.now.withLock { $0 = 1.3 }
  await mission.receive(.telemetry(sample(1)))
  await mission.receive(.telemetry(sample(1.1)))
  await mission.receive(.telemetry(sample(1.2)))
  await mission.receive(picture(1, 1.15, key: true))
  try await eventually { await stream.tracked.count == 1 }
  #expect(await stream.reports == [1.1])
  // The same report again. Decoded, but not tracked.
  await mission.receive(picture(2, 1.19))
  await mission.receive(picture(3, 1.25))
  try await eventually { await stream.tracked.count == 2 }
  #expect(await stream.reports == [1.1, 1.2])
  #expect(await stream.decoded == [1.15, 1.19, 1.25])
  try await mission.close()
}

@Test func afterAMissingPictureOnlyAKeyPictureCounts() async throws {
  let stream = Stream()
  let hand = Hand()
  let mission = try await placed(stream, hand)
  hand.now.withLock { $0 = 2 }
  await mission.receive(.telemetry(sample(1.6)))
  await mission.receive(picture(1, 1.6))
  await mission.receive(picture(2, 1.65, key: true))
  // Unreadable, so the next one has nothing to build on.
  await mission.receive(
    .video(VideoUnit(codec: .hevc, receivedAt: 1.7, keyframe: false, annexB: Data())))
  await mission.receive(picture(4, 1.75))
  await mission.receive(picture(5, 1.8, key: true))
  // Resent packets can turn two times around.
  await mission.receive(picture(6, 1.79))
  await mission.receive(picture(7, 1.9))
  try await eventually { await stream.decoded.last == 1.9 }
  let decoded = await stream.decoded
  #expect(!decoded.contains(1.6) && !decoded.contains(1.75))
  #expect(await stream.broken == 0)
  #expect(await !stream.pictures.contains(1.79))
  try await mission.close()
}
