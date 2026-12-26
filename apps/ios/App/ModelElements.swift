import SwiftUI

@MainActor struct ModelRing: View {
  let id: String
  var interactive = true
  private var queue: ModelQueue { .shared }
  @ViewBuilder var body: some View {
    if let job = queue.jobs[id] {
      let failed = job.phase == .failed || job.phase == .cancelled
      let ready = job.phase == .ready
      let resumable = queue.awaitingResume.contains(id)
      let tint = failed ? Color.red : ready ? HexStyle.teal : HexStyle.amber
      let image =
        failed || resumable ? "play.fill" : ready
          ? "cube.fill"
          : queue.hot ? "thermometer.high" : job.phase == .running ? "cube" : "pause.fill"
      let glyph = ZStack {
        Circle().stroke(.white.opacity(0.16), lineWidth: 2)
        Circle().trim(from: 0, to: CGFloat(job.progress))
          .stroke(tint, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
          .rotationEffect(.degrees(-90))
        Image(systemName: image).foregroundStyle(tint)
      }.frame(width: 38, height: 38).padding(3)
        .accessibilityElement(children: .ignore).accessibilityLabel("Phone model")
        .accessibilityValue("\(job.error ?? job.phase.rawValue), \(Int(job.progress * 100)) percent")
      if interactive && !ready {
        Button {
          if resumable { queue.resume(id) }
          else if failed { queue.retry(id) }
          else { queue.cancel(id) }
        } label: {
          glyph
        }
        .accessibilityLabel(resumable ? "Resume phone model" : failed ? "Retry phone model" : "Cancel phone model")
        .accessibilityValue(job.error ?? job.phase.rawValue)
        .accessibilityIdentifier("model.action")
        .disabled(!queue.enabled || (queue.active == id && job.phase != .running))
      } else {
        glyph
      }
    }
  }
}

extension View {
  func instrument() -> some View {
    self.font(.system(size: 19, weight: .medium, design: .rounded))
      .frame(width: 48, height: 48).contentShape(Circle())
      .background(.ultraThinMaterial, in: Circle())
      .overlay(Circle().stroke(.white.opacity(0.14), lineWidth: 0.7))
  }
}

/// System alerts can discard custom button images. A sheet keeps both choices visible.
@MainActor struct ScanConfirmation: View {
  enum Action { case refine, delete }
  let action: Action
  let confirm: @MainActor () -> Void
  @Environment(\.dismiss) private var dismiss

  var body: some View {
    VStack(spacing: 22) {
      HStack {
        Image(systemName: action == .delete ? "trash" : "cloud")
          .foregroundStyle(action == .delete ? HexStyle.red : HexStyle.amber)
          .accessibilityLabel(action == .delete ? "Delete local scan" : "Refine in cloud")
        if action == .refine {
          Text("≈ \(CaptureStatus.cloudRefineEstimatedCost)").monospacedDigit()
        }
      }.font(.title2.bold())
      HStack(spacing: 16) {
        Button(role: .cancel) { dismiss() } label: {
          Text("Cancel").font(.inter(17, .medium)).frame(width: 130, height: 50)
            .background(HexStyle.panel, in: Capsule())
        }
          .accessibilityIdentifier(action == .delete ? "capture.cancelDelete" : TrainingID.decline)
        Button(role: action == .delete ? .destructive : nil) {
          confirm()
          dismiss()
        } label: {
          Text(action == .delete ? "Delete" : "Refine").font(.inter(17, .semibold)).frame(width: 130, height: 50)
            .foregroundStyle(.black)
            .background(action == .delete ? HexStyle.red : HexStyle.amber, in: Capsule())
        }.accessibilityLabel(action == .delete ? "Delete local scan" : "Refine in cloud")
          .accessibilityIdentifier(action == .delete ? "capture.confirmDelete" : TrainingID.confirm)
      }.buttonStyle(.plain)
    }
    .presentationDetents([.height(170)])
    .presentationDragIndicator(.hidden)
  }
}
