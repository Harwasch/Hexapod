import Testing
import LiveSplat

@Test func onlySevereMotionGetsText() {
  #expect(ScanGuidance.hint(for: .steady) == nil)
  #expect(ScanGuidance.hint(for: .slowDown) == nil)
  #expect(ScanGuidance.hint(for: .tooFast) == "Slow down")
}
