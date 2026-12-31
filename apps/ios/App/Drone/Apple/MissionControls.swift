#if os(iOS) && canImport(SwiftUI)
  import SwiftUI

  struct MissionButton: ButtonStyle {
    var primary = true
    func makeBody(configuration: Configuration) -> some View {
      Group {
        if primary {
          configuration.label.panelAction()
        } else {
          configuration.label.font(.instrument(.label, strong: true))
            .frame(maxWidth: .infinity, minHeight: 56)
            .background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.large))
            .overlay(RoundedRectangle(cornerRadius: HexStyle.large).strokeBorder(HexStyle.line))
        }
      }.foregroundStyle(HexStyle.ink).opacity(configuration.isPressed ? 0.74 : 1)
    }
  }

  struct FlightStopLabel: View {
    var body: some View {
      Label("Stop", systemImage: "stop.fill")
        .font(.instrument(.label, strong: true)).foregroundStyle(HexStyle.bg)
        .frame(maxWidth: .infinity, minHeight: 60)
        .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.large))
    }
  }

  /// Reserve the clearance even with the smallest text or no telemetry.
  struct FlightReadout<Content: View>: View {
    var small: Bool
    @ViewBuilder var content: () -> Content

    var body: some View {
      VStack(spacing: small ? 10 : 14, content: content)
        .padding(.bottom, small ? 10 : 14)
        .frame(minHeight: small ? 75 : 94, alignment: .bottom)
    }
  }

  struct MissionHeading: View {
    let title: String
    let step: Int
    var compact = false
    @Environment(\.accessibilityReduceMotion) private var reduced

    var body: some View {
      VStack(alignment: .leading, spacing: 6) {
        HStack(spacing: 5) {
          Text("0\(step)").font(.counter(.body)).foregroundStyle(HexStyle.mute)
          ForEach(1...5, id: \.self) { i in
            Capsule().fill(i == step ? HexStyle.ink : i < step ? HexStyle.mute : HexStyle.line)
              .frame(width: i == step ? 24 : 14, height: 3)
          }
        }.accessibilityHidden(true)
        Text(title).placeTitle(compact ? .title : .display).minimumScaleFactor(0.55)
          .accessibilityAddTraits(.isHeader).accessibilityIdentifier("drone.stage")
          .contentTransition(.opacity)
          .animation(reduced ? nil : .easeOut(duration: 0.24), value: title)
      }.allowsHitTesting(false)
    }
  }

  struct MissionInputIcon: View {
    let symbol: String
    var emphasized = true
    var small: Bool

    var body: some View {
      Image(systemName: symbol)
        .foregroundStyle(HexStyle.ink).frame(width: small ? 46 : 52, height: small ? 46 : 52)
        .background(HexStyle.line, in: Circle())
        .overlay(Circle().strokeBorder(HexStyle.ink.opacity(emphasized ? 0.35 : 0), lineWidth: 1.5))
    }
  }

  struct MissionWave: View {
    @Environment(\.accessibilityReduceMotion) private var reduce
    var small = false
    var body: some View {
      TimelineView(.animation(minimumInterval: 0.06, paused: reduce)) { context in
        let phase = reduce ? 0 : context.date.timeIntervalSinceReferenceDate * 4.18
        HStack(spacing: small ? 2 : 4) {
          ForEach(0..<5, id: \.self) { i in
            let size = [0.22, 0.58, 0.95, 0.58, 0.22][i]
            let gain = reduce ? 1 : 0.675 + 0.325 * cos(phase + Double(i))
            Capsule().frame(width: small ? 3 : 4, height: (small ? 19 : 40) * size * gain)
          }
        }.frame(height: small ? 19 : 40)
      }.accessibilityElement().accessibilityLabel(small ? "Listening for yes or no" : "Listening")
    }
  }
#endif
