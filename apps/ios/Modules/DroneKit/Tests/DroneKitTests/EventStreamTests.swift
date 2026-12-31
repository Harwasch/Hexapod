import Foundation
import Testing
@testable import DroneKit

@Test func slowReaderKeepsLinkAndSafetyTransitions() async {
  let events = DroneEventBuffer()
  let stream = events.stream
  var t = Telemetry(receivedAt: 1, flight: .flying, motorsOn: true, batteryPercent: 80)
  events.yield(.link(.ready))
  events.yield(.telemetry(t))
  events.yield(.link(.lost("Radio")))
  events.yield(.link(.searching))
  events.yield(.link(.ready))
  for i in 1...500 {
    t.receivedAt = Double(i)
    t.batteryCritical = i == 5
    t.landingDemanded = i == 15
    t.confirmationRequestedAt = i == 25 ? 25 : nil
    if i == 35 { t.flight = .landing }
    if i >= 40 { t.velocity = i == 50 ? [0, -0.5, 0] : .zero }
    if i >= 55 { t.height = i == 60 ? .nan : 1 }
    events.yield(.telemetry(t))
    events.yield(.video(.init(codec: .hevc, receivedAt: t.receivedAt, keyframe: true, annexB: Data([1]))))
  }
  events.finish()
  var links = [DroneEvent.Link](), times = [Double](), pictures = [Double]()
  for await event in stream {
    switch event {
    case .link(let link): links.append(link)
    case .telemetry(let sample): times.append(sample.receivedAt)
    case .video(let video): pictures.append(video.receivedAt)
    }
  }
  #expect(links == [.ready, .lost("Radio"), .searching, .ready])
  #expect(times == [1, 1, 5, 6, 15, 16, 25, 26, 35, 40, 50, 51, 55, 60, 61, 500])
  #expect(pictures == [500])
}

@Test func cancelledReaderCannotStrandItsWaiter() async {
  let events = DroneEventBuffer()
  let read = Task {
    var iterator = events.stream.makeAsyncIterator()
    return await iterator.next()
  }
  read.cancel()
  #expect(await read.value == nil)
  events.finish()
}
