import SwiftUI

/// The sRGB components and names from the shared phone and web palette.
enum HexStyle {
  static let bg = rgb(0x0e0f0f)
  static let up = rgb(0x191b1b)
  static let line = rgb(0x2d3030)
  static let ink = rgb(0xf5f4f0)
  static let mute = rgb(0xa7aca8)
  static let live = rgb(0x3fd0c9)
  static let rec = rgb(0xff4d4d)
  static let caution = rgb(0xffcf87)
  static let glass = rgb(0x1c1e1e).opacity(0.88)

  private static func rgb(_ value: Int) -> Color {
    Color(.sRGB, red: Double(value >> 16) / 255,
      green: Double((value >> 8) & 255) / 255, blue: Double(value & 255) / 255)
  }

  static let small: CGFloat = 12
  static let large: CGFloat = 20
  // Fully rounded controls use Capsule or Circle so the radius follows Dynamic Type.
  enum Size: CGFloat {
    case caption = 13, body = 15, label = 17, title = 24, display = 40

    var style: Font.TextStyle {
      switch self {
      case .caption: .footnote
      case .body: .subheadline
      case .label: .body
      case .title: .title2
      case .display: .largeTitle
      }
    }
  }
}

extension Font {
  static func instrument(_ size: HexStyle.Size, strong: Bool = false) -> Font {
    .custom(strong ? "InstrumentSans-SemiBold" : "InstrumentSans-Medium",
      size: size.rawValue, relativeTo: size.style)
  }

  static func counter(_ size: HexStyle.Size) -> Font {
    instrument(size).monospacedDigit()
  }
}

extension View {
  func placeTitle(_ size: HexStyle.Size = .title) -> some View {
    font(.instrument(size, strong: true))
      .tracking(size.rawValue * (size == .title ? -0.035 : -0.025))
      .lineLimit(1)
  }
}

struct HexSwitchMark: View {
  let isOn: Bool

  var body: some View {
    Capsule().fill(isOn ? HexStyle.ink : HexStyle.line).frame(width: 40, height: 24)
      .overlay(alignment: isOn ? .trailing : .leading) {
        Circle().fill(isOn ? HexStyle.bg : HexStyle.ink).padding(4)
      }
  }
}

struct HexToggleStyle: ToggleStyle {
  var markOnly = false
  var settingsRow = false

  func makeBody(configuration: Configuration) -> some View {
    Button { configuration.isOn.toggle() } label: {
      HStack {
        if !markOnly {
          configuration.label
          Spacer(minLength: 0)
        }
        HexSwitchMark(isOn: configuration.isOn)
      }.frame(minWidth: 44, minHeight: settingsRow ? 54 : 44)
        .padding(.horizontal, settingsRow ? 14 : 0).contentShape(Rectangle())
    }.buttonStyle(.plain)
      .accessibilityAddTraits(.isToggle)
      .accessibilityValue(configuration.isOn ? "On" : "Off")
  }
}
