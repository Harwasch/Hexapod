import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import Sortie

@Test func surveyPathsReturnAndStayAboveTheRanch() throws {
  var shapes = Set<String>()
  for seed in 1...20 {
    let world = try Site("ranch", seed: UInt64(seed)).world
    let route = SurveyRoute(world)
    shapes.insert(route.shape)
    #expect(route.point(0).position == world.launch.position)
    #expect((route.point(719.9).position - world.launch.position).norm < 1e-8)
    for i in 0..<4 {
      let delta = route.corners[i] - route.corners[(i + 1) % 4]
      #expect((30...60).contains(hypot(delta.x, delta.y)))
    }
    var minimum = Double.infinity
    var speed = 0.0
    var last = route.point(7.9).position
    for i in 80...6960 {
      let p = route.point(Double(i) * 0.1).position
      speed = max(speed, (p - last).norm * 10)
      minimum = min(
        minimum, world.clearance(at: p, halfExtents: SimulatedWorld.profile.halfExtents))
      last = p
    }
    #expect(minimum > 0)
    #expect(speed < SimulatedWorld.profile.speedCap)
  }
  #expect(shapes.count == 3)
}

@Test func delayedWeakPoseIsNotTheNextImagesReceiptTime() throws {
  let route = SurveyRoute(try Site("ranch", seed: 2).world)
  var input = route.sample(83)
  input.fix = DeliveryTime(time: 8.513)  // G's last lock, before this exposure
  var seed: UInt64 = 2
  var packet = LinkBudget(bytes: 31000, seed: &seed)
  packet.radio = 51
  packet.lost = 0
  input.link = packet
  let receipt = try #require(try input.receiptTime())
  #expect(abs(receipt - 8.631) < 1e-9)
  input.link?.radio = -1
  #expect(throws: DroneFailure.self) { try input.receiptTime() }
  input.fix = nil
  #expect(try input.receiptTime() == nil)
}
