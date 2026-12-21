import Testing
@testable import AppSupport

// The first Mesh scan after a cold start failed about 1 s in: Record re-ran ARKit
// with reconstruction and the still format while the writer started.
@Test func meshModeOpensWithItsRecordingSession() {
  let mesh = ScanCameraPlan.make(model: true, meshAllowed: true, fourK: true)
  #expect(mesh == ScanCameraPlan(mesh: true, format: .still))
  // Record then finds the session it needs and never re-runs it.
  #expect(!ScanCameraPlan.rerunAtStart(running: mesh,
    wanted: ScanCameraPlan.make(model: true, meshAllowed: true, fourK: true)))
  let splat = ScanCameraPlan.make(model: false, meshAllowed: true, fourK: true)
  #expect(splat == ScanCameraPlan(mesh: true, format: .fourK))
  #expect(!ScanCameraPlan.rerunAtStart(running: splat, wanted: splat))
  // A session opened before the mode switch is the only case that still re-runs.
  #expect(ScanCameraPlan.rerunAtStart(running: splat, wanted: mesh))
  #expect(ScanCameraPlan.rerunAtStart(running: nil, wanted: mesh))
  #expect(ScanCameraPlan.make(model: true, meshAllowed: false, fourK: false)
    == ScanCameraPlan(mesh: false, format: .standard))
}

@Test func writerSettlesOnAStableSizeAndSkipsOthers() {
  var gate = FrameSizeGate()
  // Trailing frames of the previous format never lock the scan size.
  #expect(gate.admit(width: 1920, height: 1440) == .settle)
  #expect(gate.admit(width: 4032, height: 3024) == .settle)
  #expect(gate.admit(width: 4032, height: 3024) == .settle)
  #expect(gate.admit(width: 4032, height: 3024) == .start)
  #expect(gate.size == SIMD2(4032, 3024))
  #expect(gate.admit(width: 4032, height: 3024) == .write)
  // A later size change drops that frame instead of failing the scan.
  #expect(gate.admit(width: 1920, height: 1440) == .skip)
  #expect(gate.admit(width: 4032, height: 3024) == .write)
  var empty = FrameSizeGate()
  for _ in 0..<5 { #expect(empty.admit(width: 0, height: 0) == .settle) }
}
