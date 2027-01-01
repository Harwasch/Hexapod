import Foundation
import Testing
@testable import DroneKit

private func unit(_ time: Double, key: Bool = false) -> VideoUnit {
  VideoUnit(codec: .hevc, receivedAt: time, keyframe: key, annexB: Data([1]))
}
private func drain(_ queue: inout PictureQueue) -> [Double] {
  var times = [Double]()
  while let unit = queue.next() { times.append(unit.receivedAt) }
  return times
}

@Test func picturesThatBuildOnEachOtherAllWait() {
  var queue = PictureQueue()
  queue.add(unit(1))
  #expect(drain(&queue) == [])
  queue.add(unit(2, key: true))
  for i in 3...9 { queue.add(unit(Double(i))) }
  #expect(drain(&queue) == [2, 3, 4, 5, 6, 7, 8, 9])
  queue.add(unit(10))
  #expect(drain(&queue) == [10])
}

@Test func afterAGapOnlyAKeyPictureCounts() {
  var queue = PictureQueue()
  queue.add(unit(1, key: true))
  queue.skip()
  queue.add(unit(3))
  #expect(drain(&queue) == [1])
  queue.add(unit(4, key: true))
  queue.add(unit(5))
  #expect(drain(&queue) == [4, 5])
  for i in 6...(6 + PictureQueue.limit) { queue.add(unit(Double(i))) }
  #expect(drain(&queue) == [])
}

@Test func safetyReportsPassPicturesAndDropNone() async {
  let events = DroneEventBuffer()
  let stream = events.stream
  var t = Telemetry(receivedAt: 1, flight: .flying, motorsOn: true, batteryPercent: 80)
  events.yield(.link(.ready))
  events.yield(.telemetry(t))
  for i in 2...9 {
    events.yield(.video(unit(Double(i), key: i == 2)))
    t.receivedAt = Double(i)
    t.batteryCritical = i >= 5
    events.yield(.telemetry(t))
  }
  events.finish()
  var pictures = [Double](), reports = [Double](), late = false
  for await event in stream {
    switch event {
    case .video(let picture): pictures.append(picture.receivedAt)
    case .telemetry(let sample):
      reports.append(sample.receivedAt)
      late = late || !pictures.isEmpty
    case .link: break
    }
  }
  #expect(pictures == [2, 3, 4, 5, 6, 7, 8, 9])
  #expect(reports == [1, 5, 9])
  #expect(!late)
}
