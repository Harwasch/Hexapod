import Testing
@testable import DroneKit

// Existing guard, virtual corridor and test aircraft. Record the actual
// response to a hung automatic ascent without adding any controller policy.
@Test func launchReviewInterruptedAscent() {
  for drift in [false,true] {
    var f = Fixture()
    f.prime()
    f.telemetry.flight = .takingOff
    f.telemetry.height = 0.4
    f.pose.body?.position.y = -0.6
    var last: FlightGuardCore.Reason?
    var requested = false
    for i in 0...160 {
      let t = Double(i)/20
      if drift {
        f.pose.body?.position.x = min(0.4,0.3*t)
        f.telemetry.velocity = [t < 1.3 ? 0.3 : 0,0,0]
      }
      let decision = f.step(t)
      if decision.reason != last {
        print("interruptedClimb",drift,t,decision.reason,decision.action)
        last = decision.reason
      }
      #expect(decision.sticks == .neutral)
      if decision.action == .land {
        requested = true
        break
      }
    }
    #expect(requested)
  }
}
