import Testing
import PhoneTrain

@Test func productSnapshotsOnlyRunAtSafeBoundaries() {
  #expect(TrainingSnapshotPolicy.preview(step: 40, requested: true, active: true,
    paused: false, cancelled: false, thermal: 2))
  #expect(!TrainingSnapshotPolicy.preview(step: 39, requested: true, active: true,
    paused: false, cancelled: false, thermal: 0))
  #expect(!TrainingSnapshotPolicy.preview(step: 40, requested: true, active: false,
    paused: false, cancelled: false, thermal: 0))
  #expect(!TrainingSnapshotPolicy.preview(step: 40, requested: true, active: true,
    paused: true, cancelled: false, thermal: 0))
  #expect(!TrainingSnapshotPolicy.evaluate(step: 250, requested: true, active: true,
    paused: false, cancelled: true, thermal: 0))
  #expect(!TrainingSnapshotPolicy.evaluate(step: 250, requested: true, active: true,
    paused: false, cancelled: false, thermal: 3))
  #expect(!TrainingSnapshotPolicy.evaluate(step: 250, requested: false, active: true,
    paused: false, cancelled: false, thermal: 0))
  #expect(TrainingSnapshotPolicy.evaluate(step: 250, requested: true, active: true,
    paused: false, cancelled: false, thermal: 0))
}
@Test func productETAUsesCompletedActiveSteps() {
  var eta = TrainingETA()
  #expect(eta.record(stepSeconds: 2, remaining: 9) == 18)
  #expect(eta.record(stepSeconds: 4, remaining: 8) == 24)
  #expect(eta.record(stepSeconds: .nan, remaining: 8) == 0)
  #expect(eta.record(stepSeconds: 3, remaining: -1) == 0)
}

@Test func threeGiBAdmitsQuickAndRevisedBestButRejectsQuarterScaleBest() throws {
  // msplat-ios 3.0.0 TrainingPlan, 960x540, gather, iOS 512 MiB cache.
  let available: UInt64 = 3 * 1_073_741_824
  try PhoneTrainingConfig.quick.checkMemory(estimate: 1_040_986_685, available: available)
  try PhoneTrainingConfig.best.checkMemory(estimate: 1_844_989_032, available: available)
  #expect(throws: TrainingMemoryLimit.self) {
    try PhoneTrainingConfig.best.checkMemory(estimate: 3_333_736_272, available: available)
  }
  #expect(throws: TrainingMemoryLimit.self) {
    try PhoneTrainingConfig.best.checkMemory(estimate: 70, available: 100)
  }
}
