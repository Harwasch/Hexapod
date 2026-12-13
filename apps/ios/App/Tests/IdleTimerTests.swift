import Foundation
import Testing
@testable import AppSupport

@MainActor @Test(arguments: [false, true])
func idleTimerRestoresOriginalAfterBackgroundAndOverlappingScreens(original: Bool) {
  var disabled = original
  var writes = [Bool]()
  let timer = ScanIdleTimer(read: { disabled }, write: { disabled = $0; writes.append($0) })
  let camera = UUID(), trainer = UUID()
  timer.update(camera, requested: true, active: true)
  timer.update(camera, requested: true, active: true)
  #expect(disabled)
  timer.update(camera, requested: true, active: false)
  #expect(disabled == original)
  disabled = !original // Another owner changed the preference while backgrounded.
  timer.update(camera, requested: true, active: true)
  timer.update(trainer, requested: true, active: true)
  timer.release(camera)
  timer.release(camera)
  #expect(disabled)
  timer.release(trainer)
  #expect(writes == [true, original, true, !original])
}

@MainActor @Test func scanAndTrainingReleaseOnTerminalStates() {
  var disabled = false
  let timer = ScanIdleTimer(read: { disabled }, write: { disabled = $0 })
  let screen = UUID()
  for phase in [CapturePhase.idle, .starting, .recording(Date()), .stopping, .failed, .saved(URL(fileURLWithPath: "/scan"))] {
    timer.update(screen, requested: phase.keepsScreenAwake, active: true)
    #expect(disabled == (phase == .idle || phase.isBusy))
  }
  for end in [TrainingStage.cancelled, .failed, .result, .paused, .cooling, .choosing] {
    for stage in [TrainingStage.preparing, .training, .settling] {
      timer.update(screen, requested: stage.keepsScreenAwake, active: true)
      #expect(disabled)
    }
    timer.update(screen, requested: end.keepsScreenAwake, active: true)
    #expect(!disabled)
  }
}
