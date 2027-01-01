import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

struct RoomFinishTests {
  @Test func everyNewBearingAndPairBuysMoreTime() {
    var life = RoomTaskLife()
    for i in 0..<20 {
      for j in 0..<3 {
        let p = Point(Double(i), Double(j), 0)
        life.record(at: p, gain: 0, missed: [i * 4 + j])
        #expect(!life.exhausted)
      }
      life.record(at: Point(Double(i), 4, 0), gain: 1, missed: [])
      #expect(!life.exhausted)
    }
    for j in 0..<4 { life.record(at: Point(0, Double(j), 1), gain: 0, missed: [990]) }
    #expect(life.exhausted)
    #expect(!life.available(patch: 990))
  }

  @Test func dropMissedPlacesAndPatchesEvenIfOthersGain() {
    var life = RoomTaskLife()
    for _ in 0..<2 {
      life.record(at: .zero, gain: 0, missed: [22])
      life.record(at: Point(0, 0, 1), gain: 1, missed: [23])
    }
    #expect(!life.available(at: Point(0.01, 0, 0)))
    #expect(!life.available(patch: 22))
    #expect(!life.available(patch: 23))
    #expect(life.available(at: Point(0, 0, 1)))
    #expect(!life.exhausted)
  }

  @Test func exactClosePairAndZeroRepeatGain() throws {
    let planner = try RoomFlightTests().makePlan()
    let target = RoomPatch(centre: .zero, normal: Point(0, 1, 0), area: 1)
    var bank = RoomFinish(targets: [target], lens: planner.profile.lens)
    func pose(_ x: Double, _ z: Double) -> RoomView {
      RoomView(node: 0, position: Point(x, 1.26, z), yaw: 0, pitch: -atan2(1.26, z))
    }
    #expect(bank.capture(pose(0, 3)) == 0)
    #expect(bank.capture(pose(-0.5, 1)) == 1)
    #expect(bank.capture(pose(-0.5, 1)) == 0)
    #expect(bank.capture(pose(0.5, 1)) == 1)
    #expect(bank.capture(pose(0.6, 1)) == 0)
  }

  @Test func aColdStartNeedsTwoAdmissibleBearings() throws {
    let planner = try RoomFlightTests().makePlan()
    let target = RoomPatch(centre: .zero, normal: Point(0, 1, 0), area: 1)
    var bank = RoomFinish(targets: [target], lens: planner.profile.lens)
    let a = RoomView(node: 0, position: Point(-0.5, 1.26, 1), yaw: 0, pitch: -0.86)
    let b = RoomView(node: 1, position: Point(0.5, 1.26, 1), yaw: 0, pitch: -0.86)
    bank.add(a)
    bank.add(b)
    #expect(bank.pick(from: a, station: { _ in true }, reject: { _ in "proof" }) == nil)
    #expect(
      bank.pick(from: a, station: { _ in true }, reject: { $0.node == 1 ? "proof" : nil }) == nil)
    #expect(bank.pick(from: a, station: { _ in true }, reject: { _ in nil }) != nil)
  }

  @Test func equalGainPrefersShortGentleTurn() throws {
    let plan = try RoomFlightTests().makePlan()
    let target = RoomPatch(centre: .zero, normal: Point(0, 1, 0), area: 1)
    var bank = RoomFinish(targets: [target], lens: plan.profile.lens)
    let first = RoomView(node: 0, position: Point(-0.5, 1.26, 1), yaw: 0, pitch: -0.86)
    #expect(bank.capture(first) == 1)
    for yaw in [-0.6, 0.0] {
      bank.add(RoomView(node: 1, position: Point(0.5, 1.26, 1), yaw: yaw, pitch: -0.86))
    }
    #expect(bank.pick(from: first, station: { _ in true }, reject: { _ in nil })?.yaw == 0)
  }
}

extension RoomFinishTests {
  @Test func aWallWithOneWitnessStillNeedsItsPartner() throws {
    let planner = try RoomFlightTests().makePlan()
    let wall = RoomPatch(centre: Point(0, 0, -2), normal: Point(0, 0, 1), area: 1)
    var bank = RoomFinish(targets: [wall], lens: planner.profile.lens)
    bank.fine = false
    let a = RoomView(node: 0, position: .zero, yaw: 0, pitch: 0)
    let b = RoomView(node: 1, position: Point(0.85, 0, 0), yaw: 0, pitch: 0)
    #expect(bank.capture(a) == 0)
    #expect(bank.paired.isEmpty)
    for _ in 0..<4 { bank.failed(a) }
    bank.add(b)
    let partner = try #require(bank.pick(from: a, station: { _ in true }, reject: { _ in nil }))
    #expect(bank.capture(partner) == 1)
    #expect(bank.capture(partner) == 0)
    #expect(bank.paired == [0])
  }
}
