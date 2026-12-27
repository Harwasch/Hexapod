import Foundation
import Testing

@testable import LiveLink

private final class Seconds: @unchecked Sendable {
  private let lock = NSLock()
  private var time = ContinuousClock.now
  func advance() { lock.withLock { time += .seconds(1) } }
  var now: ContinuousClock.Instant { lock.withLock { time } }
}

@Test(arguments: [5, 180, 500])
func simulatedStableAndCollapsedLinks(mbps: Int) {
  let clock = Seconds()
  var budget = UplinkBudget(now: { clock.now })
  budget.cellular = mbps == 5
  budget.roomRTT(seconds: 0.025)  // empty link before the first transfer
  var delayed = 0
  var sent = 0.0
  var room = 0.0
  var queue = 0.0
  for second in 0..<90 {
    let capacity = (30..<45).contains(second) ? 5.0 : Double(mbps)
    let plan = budget.plan()
    #expect((1...4).contains(plan.uploads))
    #expect(plan.maxBytes <= 8 << 20)
    #expect((500_000...6_000_000).contains(plan.videoBitrate))
    #expect((640...1920).contains(plan.width))
    #expect((2...5).contains(plan.pairsHz) && plan.shapeHz <= 30)
    if mbps == 5 { #expect(!plan.movie) }
    // A stream is limited by its own request cycle as well as the shared pipe.
    // Setup RTT consumes a larger share of a transfer on faster links.
    let preview =
      Double(plan.videoBitrate) / 1e6 + Double(plan.shapeHz) * 0.1 + Double(plan.pairsHz) * 0.18
    let available = max(0, capacity - preview)
    let bits = Double(plan.maxBytes) * 8 / 1e6
    let raw = Double(plan.uploads) * bits / (0.18 + bits / capacity)
    let offer = plan.depth ? min(raw, (plan.pacing ?? .infinity) / 125_000) : 0
    let delivered = min(offer, available)
    // Finite sender queue, drained while probing is suspended.
    queue = min(capacity * 0.2, max(0, queue + preview + offer - capacity))
    let rtt = 0.025 + queue / capacity
    delayed = rtt > 0.075 ? delayed + 1 : 0
    #expect(delayed <= 2)
    if delivered > 0 { budget.goodput(bytesPerSecond: delivered * 125_000) }
    budget.roomRTT(seconds: rtt)
    if (5..<30).contains(second) || second >= 55 {
      sent += delivered
      room += available
    }
    clock.advance()
  }
  print("Simulated \(mbps) Mbit/s: \(100 * sent / room)% of spare capacity")
  #expect(sent >= 0.8 * room)
}

@Test func budgetRespondsToHeatPressureFailuresAndStalledRoom() {
  let clock = Seconds()
  var budget = UplinkBudget(now: { clock.now })
  budget.roomRTT(seconds: 0.04)
  for lane in 1...4 {
    budget.goodput(bytesPerSecond: Double(lane) * 12_000_000)
    clock.advance()
    _ = budget.plan()
  }
  let peak = budget.plan()
  #expect(peak.movie && peak.sharp && peak.depth)
  #expect(peak.uploads == 4 && peak.videoBitrate == 6_000_000 && peak.width == 1920)
  #expect(peak.shapeHz == 30 && peak.pairsHz == 5)
  budget.cellular = true
  #expect(!budget.plan().movie)
  budget.allowCellular = true
  #expect(budget.plan().movie)
  budget.heat = .serious
  #expect(budget.plan().uploads == 2 && budget.plan().videoBitrate == 3_000_000)
  budget.heat = .critical
  #expect(budget.plan().stopped)
  budget.heat = .nominal
  budget.lowPower = true
  #expect(budget.plan().uploads < 4)
  budget.lowPower = false
  budget.pressure(seconds: 3.1)
  #expect(!budget.plan().movie && !budget.plan().depth)
  budget.pressure(seconds: 0.5)
  clock.advance()
  #expect(budget.plan().movie)
  clock.advance()
  budget.reliableWait(.milliseconds(201))
  #expect(!budget.plan().depth && budget.plan().shapeHz > 0)
  clock.advance()
  budget.failed()
  #expect(!budget.plan().movie && budget.plan().uploads == 1)
}

@Test func flatGoodputReleasesTheExtraLaneAndRoomDelayPreemptsBulk() {
  let clock = Seconds()
  var budget = UplinkBudget(now: { clock.now })
  budget.roomRTT(seconds: 0.12)
  for _ in 0..<2 {
    budget.goodput(bytesPerSecond: 10_000_000)
    clock.advance()
    _ = budget.plan()
  }
  #expect(budget.plan().uploads == 1)
  budget.roomRTT(seconds: 0.175)
  #expect(budget.plan().depth)
  budget.roomRTT(seconds: 0.181)
  let drain = budget.plan()
  #expect(!drain.depth && !drain.movie && !drain.sharp)
  #expect(drain.pairsHz == 2 && drain.videoBitrate == 500_000)
}

@Test func pairScheduleTracksBudgetWithoutReplayingStartupSlots() {
  var schedule = SurfaceSchedule()
  schedule.connected(room: "a", sensor: "b")
  #expect(schedule.topic(at: 0, pending: false, hz: 5) == "still")
  schedule.sending(1)
  #expect(schedule.topic(at: 0.19, pending: false, hz: 5) == nil)
  #expect(schedule.topic(at: 0.2, pending: false, hz: 2) == "still")
  schedule.sending(2)
  #expect(schedule.topic(at: 0.6, pending: false, hz: 2) == nil)
  #expect(schedule.topic(at: 0.7, pending: false, hz: 2) == SurfacePair.topic)
}

@Test func constrainedLinksReserveRoomForGeometryAndSharpPhotosBeforeVideo() {
  let clock = Seconds()
  var budget = UplinkBudget(now: { clock.now })
  budget.sharpBytesPerSecond = 1_500_000
  budget.goodput(bytesPerSecond: 2_000_000)
  clock.advance()
  let plan = budget.plan()
  #expect(plan.shapeHz == 30 && plan.pairsHz == 5)
  #expect(plan.sharp && plan.videoBitrate == 500_000)
  #expect(!plan.movie)
}

@Test func recorderDropsTrimOneLaneAndOnlyBurstsPauseUploads() {
  let clock = Seconds()
  var budget = UplinkBudget(now: { clock.now })
  for lane in 1...3 {
    budget.goodput(bytesPerSecond: Double(lane) * 10_000_000)
    clock.advance()
    _ = budget.plan()
  }
  #expect(budget.plan().uploads == 4)
  budget.droppedFrame()
  #expect(budget.plan().uploads == 3 && budget.plan().depth && budget.plan().movie)
  clock.advance()
  budget.goodput(bytesPerSecond: 31_000_000)
  #expect(budget.plan().uploads == 3)
  clock.advance()
  #expect(budget.plan().uploads == 4)

  budget.droppedFrame()
  clock.advance()
  budget.droppedFrame()
  #expect(budget.plan().depth && budget.plan().uploads == 3)
  clock.advance()  // first drop has left the two-second window
  budget.droppedFrame()
  #expect(budget.plan().depth)
  budget.droppedFrame()
  #expect(!budget.plan().depth && !budget.plan().movie)
  clock.advance()
  #expect(!budget.plan().depth)
  clock.advance()
  budget.droppedFrame()
  #expect(budget.plan().uploads == 1 && budget.plan().depth)
}
