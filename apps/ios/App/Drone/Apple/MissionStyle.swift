#if os(iOS) && canImport(SwiftUI)
  import SwiftUI

  enum MissionInk {
    static func rgb(_ c: Int) -> Color {
      Color(
        .sRGB, red: Double(c >> 16) / 255, green: Double(c >> 8 & 255) / 255,
        blue: Double(c & 255) / 255)
    }
    static let bg = rgb(0x0e0f0f), panel = rgb(0x191b1b), line = rgb(0x2d3030)
    static let ink = rgb(0xf5f4f0), mute = rgb(0xa7aca8), warm = rgb(0xffcf87),
      glass = rgb(0x1c1e1e).opacity(0.88)
    static func face(_ size: CGFloat = 15, _ strong: Bool = false) -> Font {
      .custom(
        strong ? "InstrumentSans-SemiBold" : "InstrumentSans-Medium", size: size,
        relativeTo: size == 40 ? .largeTitle : .body)
    }
  }

  struct MissionButton: ButtonStyle {
    var primary = true
    var height: CGFloat = 60
    func makeBody(configuration: Configuration) -> some View {
      configuration.label.font(MissionInk.face(17, true)).multilineTextAlignment(.center)
        .foregroundStyle(primary ? MissionInk.bg : MissionInk.ink)
        .padding(.horizontal, 7).frame(maxWidth: .infinity, minHeight: height)
        .background(
          primary ? MissionInk.ink : MissionInk.panel,
          in: RoundedRectangle(cornerRadius: height == 60 ? 20 : 14)
        )
        .opacity(configuration.isPressed ? 0.74 : 1)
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
