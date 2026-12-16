import SwiftUI

@MainActor struct ModelRing: View {
  let id: String
  var interactive = true
  private var queue: ModelQueue { .shared }
  @ViewBuilder var body: some View {
    if let job = queue.jobs[id] {
      let failed = job.phase == .failed || job.phase == .cancelled
      let ready = job.phase == .ready
      let tint = failed ? Color.red : ready ? HexStyle.teal : HexStyle.amber
      let image =
        failed
        ? "arrow.clockwise"
        : ready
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
        .accessibilityValue("\(job.phase.rawValue), \(Int(job.progress * 100)) percent")
      if interactive && !ready {
        Button {
          if failed { queue.retry(id) } else { queue.cancel(id) }
        } label: {
          glyph
        }
        .accessibilityLabel(failed ? "Retry phone model" : "Cancel phone model")
        .accessibilityIdentifier("model.action")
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
