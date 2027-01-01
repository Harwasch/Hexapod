import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

struct WithdrawalTests {
  private let key = Key(0, 6, -6)
  private func room() -> Survey {
    let w = SimulatedWorld(home: 1)
    return Survey(volume: Volume(space: w.space, launch: w.launch.position))
  }

  // Look through the same voxel from one or several camera centres.
  private func frame(
    _ time: Double, _ depth: Float, x: Double = 0, miss: Double = 0,
    error: Double = 0.01, relative: Double = 0
  ) -> DepthView {
    let origin = key.centre + Point(x, 0, 0.96)
    let pose = SimulatedWorld.pose(at: origin, yaw: atan((miss - x) / 0.96))
    var view = DepthView(
      time: time, width: 1, height: 1, metres: [depth], lens: SimulatedWorld.lens,
      camera: pose, relativeError: relative)
    view.positionBound = error
    view.possibleObstacles = [0]
    return view
  }

  private func corridor() -> Survey {
    var s = room()
    // A measured back surface, then independent looks through the corridor.
    s.observe(frame(0, 1.28), spin: true)
    for (i, x) in [-0.28, 0, 0.28].enumerated() {
      s.observe(frame(Double(i + 1), 2.6, x: x), spin: true)
    }
    return s
  }

  @Test func movingPersonPetAndDoorClosePreviouslyTraversableAir() {
    // Different depths inside the cell, including its near and far faces.
    for depth: Float in [0.89, 0.96, 1.03] {
      var s = corridor()
      #expect(s.volume.state(key) == .free)
      s.observe(frame(1, depth))
      #expect(s.volume.state(key) == .solid)
      #expect(!s.volume.open(key, lifting: false))
      s.observe(frame(1.1, 1.28, relative: 0.14))
      #expect(s.volume.state(key) == .solid)
    }
  }

  @Test func novelReturnWhoseBandAloneCoversATrueNearEdgeStopsMotion() {
    var s = corridor()
    // A real foreground edge at 0.96 measured too far. No known surface at 1.12.
    s.observe(frame(1, 1.12, relative: 0.1))
    #expect(!s.volume.open(key, lifting: false))
    #expect(s.volume.state(key) != .solid)
    #expect(s.volume.state(Key(key.centre - Point(0, 0, 0.16))) == .solid)
  }

  @Test func oldClearanceCannotConcealALaterDirectHit() {
    var s = corridor()
    s.observe(frame(1, 1.28, relative: 0.14))
    #expect(s.volume.open(key, lifting: false))
    s.observe(frame(1.1, 0.96))
    #expect(s.volume.state(key) == .solid)
    for i in 1...5 { s.observe(frame(2 + Double(i), 2.6)) }
    #expect(s.volume.state(key) == .solid)
  }

  @Test func uncertaintyCannotCreateFreeAirOrLastIndefinitely() {
    var empty = room()
    empty.observe(frame(1, 1.28, relative: 0.14))
    #expect(!empty.volume.open(key, lifting: false))
    #expect(empty.volume.state(key) != .solid)
    var proven = corridor()
    proven.observe(frame(1, 1.28, relative: 0.14))
    #expect(proven.volume.state(key) == .free)
    proven.observe(frame(1.51, 0))
    #expect(!proven.volume.open(key, lifting: false))
    var one = room()
    for i in 0...4 { one.observe(frame(Double(i), 1.28), spin: true) }
    one.observe(frame(1, 1.28, relative: 0.14))
    #expect(!one.volume.open(key, lifting: false))
  }

  @Test func slidOrGrazingPositionsCannotReopenALeg() {
    for (miss, error) in [(0.0, 0.1), (0.07, 0.03)] {
      var s = room()
      s.observe(frame(1, 0.96))
      for (i, x) in [-0.32, 0, 0.32, 0.65].enumerated() {
        s.observe(frame(Double(i + 2), 2.6, x: x, miss: miss, error: error))
      }
      #expect(s.volume.state(key) == .solid)
    }
  }

  @Test func reopeningRequiresThreeActualBaselinesAfterTheLastHit() {
    var s = room()
    s.observe(frame(1, 0.96))
    for i in 2...6 { s.observe(frame(Double(i), 2.6)) }
    #expect(s.volume.state(key) == .solid)
    s.observe(frame(7, 2.6, x: -0.28))
    #expect(s.volume.state(key) == .solid)
    s.observe(frame(8, 0.96))
    s.observe(frame(9, 2.6, x: -0.28))
    s.observe(frame(10, 2.6, x: 0.28))
    s.observe(frame(10, 2.6))
    s.observe(frame(9, 2.6))
    s.observe(frame(11, 2.6, error: .nan))
    #expect(s.volume.state(key) == .solid)
    s.observe(frame(12, 2.6))
    #expect(s.volume.state(key) == .free)
  }
}

extension WithdrawalTests {
  @Test func aFirstWarningMustDominateEvenStrongHistoryAndARecognisedWall() {
    var s = corridor()
    // The physical object is 32 cm nearer than the reported back surface.
    // A second pixel sees an unconfirmed foreground on that same ray.
    var edge = frame(1, 1.28, relative: 0.14)
    edge.width = 2
    edge.lens.fx = 10
    edge.metres = [1.28, 0]
    edge.possibleObstacles = [0, 0.96]
    s.observe(edge)
    #expect(!s.volume.open(key, lifting: false))
  }

  @Test func aSecondBandFromAnotherPlaceWithdrawsEvenStrongAir() {
    var s = corridor()
    s.observe(frame(1, 1.28, relative: 0.14))
    #expect(s.volume.state(key) == .free)
    s.observe(frame(1.2, 1.28, x: -0.26, relative: 0.14))
    #expect(!s.volume.open(key, lifting: false))
  }

  @Test func aClearingRayMustAlsoPassTheFarSide() {
    var s = room()
    s.observe(frame(1, 0.96))
    for (i, x) in [-0.24, 0, 0.24].enumerated() {
      // Just inside the next cell. The return cannot certify the rear corners.
      let depth = hypot(0.96, x) + 0.11
      s.observe(frame(Double(i + 2), Float(depth), x: x))
    }
    #expect(s.volume.state(key) == .solid)
  }
}

extension WithdrawalTests {
  @Test func bodyOrCameraCentreIsNeverAFullCellWitness() {
    for error in [0, 0.10] {
      var s = room()
      for i in 0...4 {
        var d = frame(Double(i), 2.6, error: error)
        d.camera.position = key.centre
        s.observe(d)
      }
      s.observe(frame(5, 1.28, relative: 0.14))
      #expect(!s.volume.open(key, lifting: false))
    }
  }

  @Test func collinearMotionAndOverlappingErrorDiscsDoNotCount() {
    for side in [false, true] {
      var s = room()
      s.observe(frame(0, 0.96))
      for i in 1...3 {
        var d = frame(Double(i), 2.6, x: side ? 0.20 * Double(i - 2) : 0, error: 0.05)
        if !side { d.camera.position.z += 0.25 * Double(i) }
        s.observe(d)
      }
      #expect(s.volume.state(key) == .solid)
    }
  }
}

extension WithdrawalTests {
  @Test func repeatedBandCannotRenewOrClearAPendingWithdrawal() {
    var s = corridor()
    s.observe(frame(1, 1.28, relative: 0.14))
    s.observe(frame(1.49, 1.28, relative: 0.14))
    #expect(s.volume.open(key, lifting: false))
    s.observe(frame(1.5, 1.28, relative: 0.14))
    #expect(!s.volume.open(key, lifting: false))
    s.volume.agree(key, from: .zero)
    s.volume.agree(key, from: .init(1, 0, 0))
    #expect(!s.volume.open(key, lifting: false))
    for (i, x) in [-0.28, 0, 0.28].enumerated() {
      s.observe(frame(Double(i + 2), 2.6, x: x))
    }
    #expect(s.volume.open(key, lifting: false))
  }
}
