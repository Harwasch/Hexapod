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

@Test func roomRetriesRefreshTheGrantAndStopOnLocalFailure() async {
  var resolutions = 0, attempts = 0, failures = 0, waits = 0
  await RoomStartRetry.run(sleep: { _ in
    waits += 1
    if waits > 3 { throw CancellationError() }
  }, resolve: {
    resolutions += 1
    return "decided place"
  }, stopped: { _ in failures += 1 }) { place, healthy in
    #expect(place == "decided place")
    attempts += 1
    if attempts == 1 { throw URLError(.networkConnectionLost) }
    healthy(.seconds(30))
    throw RoomLocalError.noBufferCapturer
  }
  #expect(resolutions == 2 && attempts == 2 && failures == 1)
  var retry = RoomStartRetry()
  for _ in 0..<5 { _ = retry.next(status: nil) }
  retry.connected(for: .seconds(29))
  #expect(retry.next(status: nil) == .seconds(8))
  retry.connected(for: .seconds(30))
  #expect(retry.next(status: nil) == .milliseconds(500))
  #expect(retry.next(error: RoomLocalError.audioSetup) == nil)
  #expect(retry.next(error: RoomLocalError.noBufferCapturer) == nil)
  struct PersistentEncoderError: Error {}
  var unknown = RoomStartRetry()
  for _ in 0..<3 { #expect(unknown.next(error: PersistentEncoderError()) != nil) }
  #expect(unknown.next(error: PersistentEncoderError()) == nil)
  for _ in 0..<20 { #expect(unknown.next(error: URLError(.timedOut)) != nil) }
}

@Test func lostMatchReplyCannotAskAgainOrChangeTheAnsweredPlace() async {
  var evidence = PlaceRequest(location: nil)
  let place = UUID()
  var prompts = 0
  await evidence.decide(sceneID: place) { prompts += 1; return true }
  await evidence.decide(sceneID: UUID()) { prompts += 1; return false }
  #expect(prompts == 1 && evidence.choice == place.uuidString)
  var fresh = PlaceRequest(location: nil)
  await fresh.decide(sceneID: place) { false }
  await fresh.decide(sceneID: place) { prompts += 1; return true }
  #expect(fresh.choice == "new" && prompts == 1)
}

// A continuous sensor sends only what the link carries: one frame per request from
// the publisher, which waits on each send. A slow link drops frames, never queues them.
@Test func streamNeverQueuesFramesAheadOfTheLink() {
  var gate = PreviewAdmission()
  gate.request(.stream(.scan))
  #expect(gate.take(at: 0, recording: true) != nil)
  // The publisher is still sending: thirty camera frames pass without a backlog.
  for i in 1...30 { #expect(gate.take(at: Double(i) / 30, recording: true) == nil) }
  gate.request(.stream(.scan))
  let next = gate.take(at: 1.04, recording: true)
  #expect(next?.video == true && next?.depth == true)
}

// Office: keyframes were stored turned because the worker could not tell how.
@Test func frameNoticeCarriesThePublishedRotation() throws {
  let timing = PreviewTiming(ms: 7, fx: 2, fy: 1, cx: 1, cy: 0.5, width: 2, height: 1)
  let encoder = JSONEncoder()
  encoder.outputFormatting = .sortedKeys
  let body = try encoder.encode(FrameNotice(timing: timing, rotation: 90))
  #expect(String(decoding: body, as: UTF8.self) == #"{"k":[1,1,0.5,0.5],"ms":7,"rotation":90}"#)
  let printed = try encoder.encode(FrameNotice(timing: timing, rotation: 0, print: [0, 255]))
  #expect(String(decoding: printed, as: UTF8.self).contains(#""print":"AP8=""#))
}

// The worker pairs decoded video with its notice by this print (tools/live
// tests/test_pairing.py checks the same plane gives the same bytes).
@Test func lumaPrintAveragesCellsRowByRow() {
  for (width, height) in [(64, 36), (640, 480)] {
    let stride = width + 8
    var plane = [UInt8](repeating: 9, count: stride * height)
    var sums = [Int](repeating: 0, count: 32 * 18)
    var counts = sums
    // Assign pixels to cells independently of the implementation's edge loops.
    for y in 0..<height {
      for x in 0..<width {
        let value = (x * 3 + y * 5) % 256
        plane[y * stride + x] = UInt8(value)
        let row = ((y + 1) * 18 - 1) / height
        let column = ((x + 1) * 32 - 1) / width
        sums[row * 32 + column] += value
        counts[row * 32 + column] += 1
      }
    }
    let expected = zip(sums, counts).map { UInt8((Double($0) / Double($1)).rounded()) }
    let print = plane.withUnsafeBytes {
      LumaPrint.make($0.baseAddress!, width: width, height: height, stride: stride)
    }
    #expect(print == expected)
    #expect(LumaPrint.make(plane, width: 8, height: 8, stride: 8).isEmpty)
  }
}

@Test func scanResumesWithDepthOnTheVideoTick() {
  // Watch sent video at 100 ms but last sent depth at 0. Starting Scan on
  // the next pose tick must not leave the two 15 Hz schedules 33 ms apart.
  for fps in [30, 60] {
    var gate = PreviewAdmission()
    for tick in 0...(fps / 10) {
      gate.request(.stream(.watch))
      _ = gate.take(at: Double(tick) / Double(fps), recording: false)
    }
    let resume = 0.1 + Level.scan.previewDelay(after: .watch)
    var pairs = 0
    for tick in (fps / 10 + 1)...fps {
      let time = Double(tick) / Double(fps)
      guard time >= resume else { continue }
      gate.request(.stream(.scan))
      if let plan = gate.take(at: time, recording: true) {
        #expect(plan.video == plan.depth)
        if plan.video { pairs += 1 }
      }
    }
    #expect(pairs > 0)
  }
  #expect(Level.scan.previewDelay(after: nil) == 0)
  #expect(Level.scan.previewDelay(after: .scan) == 0)
  #expect(Level.scan.previewDelay(after: .live) == 0)
}
