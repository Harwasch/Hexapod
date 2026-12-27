import Testing
@testable import AppSupport

// The laptop showed the phone's live video turned 90°.
@Test func liveVideoRotationFollowsHowThePhoneIsHeld() {
  // Portrait: the image's +X (home-button side) points down.
  #expect(PreviewRotation.degrees(upX: -1, upY: 0) == 90)
  #expect(PreviewRotation.degrees(upX: 0, upY: 1) == 0)
  #expect(PreviewRotation.degrees(upX: 0, upY: -1) == 180)
  #expect(PreviewRotation.degrees(upX: 1, upY: 0) == 270)
  // Near the diagonal the previous answer holds; flat on a table keeps it too.
  #expect(PreviewRotation.degrees(upX: -0.65, upY: 0.7, previous: 90) == 90)
  #expect(PreviewRotation.degrees(upX: -0.2, upY: 0.95, previous: 90) == 0)
  #expect(PreviewRotation.degrees(upX: 0.05, upY: 0.05, previous: 270) == 270)
  #expect(PreviewRotation.degrees(upX: .nan, upY: 0) == 90)
}
