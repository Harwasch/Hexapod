import Foundation
import Testing
@testable import LiveLink

@Test func noPreviewWorkWhilePublishingMatchingOrBackingOff() throws {
  var gate = PreviewAdmission()
  #expect(gate.take(at: 0, recording: true) == nil)
  gate.request(.place(after: 1.3))
  #expect(gate.take(at: 1, recording: true) == nil)
  let admitted = gate.take(at: 1.3, recording: true)
  let sample = try #require(admitted)
  #expect(sample.video && sample.depth && !sample.mesh)
  for i in 2...100 { #expect(gate.take(at: Double(i), recording: true) == nil) }
  gate.request(.place(after: 101))
  let untracked = gate.take(at: 101, recording: true, canMatch: false)
  #expect(untracked?.video == false && untracked?.depth == false)
  gate.request(.place(after: 200))
  let last = gate.take(at: 101, recording: false)
  let stopped = try #require(last)
  #expect(!stopped.video && !stopped.depth)
}

@Test func poseOnlyTicksDoNotCopyCameraPlanes() {
  for (level, video, depth, mesh) in [(Level.scan, 15, 15, 10), (.watch, 10, 1, 0), (.idle, 1, 0, 0)] {
    var gate = PreviewAdmission()
    var plans = [PreviewAdmission.Plan]()
    gate.request(.stream(level))
    for tick in 0..<60 {
      if let plan = gate.take(at: 100 + Double(tick) / 60, recording: level == .scan) {
        plans.append(plan)
        #expect(gate.take(at: 102, recording: true) == nil)
        gate.request(.stream(level))
      }
    }
    #expect(plans.count == level.preset.poses)
    #expect(plans.filter(\.video).count == video)
    #expect(plans.filter(\.depth).count == depth)
    #expect(plans.filter(\.mesh).count == mesh)
    gate.request(.stream(.live))
    #expect(gate.take(at: 103, recording: true)?.video == true)
    gate.request(.stream(.live))
    #expect(gate.take(at: 103, recording: true) == nil)
  }
}

@Test func roomAndMatchErrorsStayInsideThePublisher() async {
  var attempts = 0
  var delays = [Duration]()
  await RoomStartRetry.run(sleep: { delays.append($0) }) {
    attempts += 1
    switch attempts {
    case 1: throw URLError(.networkConnectionLost)
    case 2: throw RoomResponseError(status: 503)
    case 3: throw RoomResponseError(status: 403)
    default: Issue.record("denied room retried")
    }
  }
  #expect(attempts == 3)
  #expect(delays == [.milliseconds(500), .seconds(1)])
  await RoomStartRetry.run(sleep: { _ in throw CancellationError() }) {
    attempts += 1
    throw URLError(.timedOut)
  }
  #expect(attempts == 4)
}

@Test func brokenEncoderCanRecoverWithoutRestartingTheScan() async {
  struct EncoderError: Error {}
  var attempts = 0
  var waits = [Duration]()
  await RoomStartRetry.run(sleep: { waits.append($0) }) {
    attempts += 1
    if attempts == 1 { throw EncoderError() }
  }
  #expect(attempts == 2 && waits == [.milliseconds(500)])
}
