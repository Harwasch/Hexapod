import Testing
@testable import DroneKit

@Test func realAutonomyRequiresTransitionMeasurements() {
  var profile = testProfile
  profile.simulated = false
  profile.proven = FlightGuardCore.requiredProof
  profile.proven.remove("transition")
  #expect(!FlightGuardCore.eligible(profile))
}
