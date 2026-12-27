import Foundation
import Testing
@testable import LiveLink

private func saved(_ ms: UInt64, sensor: String = "phone") -> Data {
  Data(#"{"op":"upsert","element":{"id":"mesh:\#(sensor):7","deviceMs":\#(ms)}}"#.utf8)
}

private func connected(enabled: Bool = true) -> MeshRate {
  var rate = MeshRate(enabled: enabled)
  rate.viewerPing(at: 1000)
  rate.workerState(saved(1000), sensor: "phone")
  return rate
}

private func send(_ rate: inout MeshRate, _ elapsed: Duration = .milliseconds(1), mesh: Bool = true) {
  rate.beginReliable()
  rate.finishReliable(elapsed: elapsed, mesh: mesh)
}

@Test func fastSendsClimbAdditivelyAndRecoverFromSlowMeshOrDepth() {
  var rate = connected()
  for mesh in [true, false] {
    for i in 0...30 {
      #expect(rate.admission(at: 1200) == min(30, 10 + i))
      send(&rate)
    }
    send(&rate, .milliseconds(8), mesh: mesh)
    #expect(rate.admission(at: 1200) == 10)
  }
  send(&rate)
  rate.beginReliable()
  rate.finishReliable(elapsed: .milliseconds(1), mesh: true, succeeded: false)
  #expect(rate.admission(at: 1200) == 10)
  for _ in 0..<50 {
    send(&rate, .milliseconds(60))
    #expect(rate.admission(at: 1200) == 10)
  }
}

@Test func pendingReliableWorkSkipsMeshAndDoesNotBankTurns() {
  var rate = connected()
  for _ in 0..<30 { send(&rate) }
  rate.beginReliable()
  #expect(rate.admission(at: 1100) == 0)
  send(&rate, mesh: false)
  #expect(rate.admission(at: 1200) == 0)
  rate.finishReliable(elapsed: .milliseconds(200), mesh: true)
  #expect(rate.admission(at: 1300) == 10)
  send(&rate)
  #expect(rate.admission(at: 1400) == 11)
  // Even an overlap that clears between pose ticks is congestion.
  rate.beginReliable()
  send(&rate, mesh: false)
  rate.finishReliable(elapsed: .milliseconds(2), mesh: true)
  #expect(rate.admission(at: 1500) == 10)
}

@Test func boostNeedsRecentViewerAndThisSensorsPersistedDetail() {
  var rate = MeshRate(enabled: true)
  rate.viewerPing(at: 1000)
  rate.workerState(saved(1000, sensor: "phone2"), sensor: "phone")
  send(&rate)
  #expect(rate.admission(at: 1100) == 10)
  rate.workerState(saved(1000), sensor: "phone")
  send(&rate)
  #expect(rate.admission(at: 1200) == 11)
  #expect(rate.admission(at: 2001) == 10)
  rate.workerState(saved(3000), sensor: "phone")
  send(&rate)
  #expect(rate.admission(at: 3001) == 10)
}

@Test func meshSpeedNeverChangesPoseVideoOrDepthAdmission() {
  for level in Level.allCases {
    var regular = PreviewAdmission(), fast = PreviewAdmission()
    var off = connected(enabled: false), on = connected()
    var normalTicks = [Int](), fastTicks = [Int]()
    for i in 0..<240 {
      let ms = UInt64(1000 + i * 1000 / 60)
      if i % 60 == 0 { on.viewerPing(at: ms) }
      if i % 30 == 0 { on.workerState(saved(ms), sensor: "phone") }
      // A blocked send on the last second must only suppress mesh.
      if i == 180 { on.beginReliable() }
      regular.request(.stream(level))
      fast.request(.stream(level))
      let time = Double(i) / 60
      let a = regular.take(at: time, recording: true, meshHz: off.admission(at: ms))
      let b = fast.take(at: time, recording: true, meshHz: on.admission(at: ms))
      #expect((a == nil) == (b == nil))
      #expect(a?.video == b?.video && a?.depth == b?.depth)
      if a?.mesh == true {
        normalTicks.append(i)
        send(&off)
      }
      if b?.mesh == true {
        fastTicks.append(i)
        send(&on)
      }
    }
    #expect(normalTicks == (level.preset.mesh ? Array(stride(from: 0, to: 240, by: 6)) : []))
    #expect(fastTicks.filter { $0 >= 120 } == (level.preset.mesh ? Array(stride(from: 120, to: 180, by: 2)) : []))
  }
}
