#if canImport(SwiftUI)
  import SwiftUI

  /// Icon-only scan control. Share the renderer's preference instance.
  @MainActor public struct LiveSplatToggle: View {
    @ObservedObject private var preference: LiveSplatPreference
    public init(preference: LiveSplatPreference = .shared) { self.preference = preference }
    public var body: some View {
      Button {
        preference.previewEnabled.toggle()
      } label: {
        Image(systemName: preference.previewEnabled ? "sparkles" : "circle.dotted")
      }
      .accessibilityLabel("Live splat")
      .accessibilityValue(preference.previewEnabled ? "On" : "Off")
    }
  }

  @MainActor public struct LiveSplatSettingsRow: View {
    @ObservedObject private var preference: LiveSplatPreference
    public init(preference: LiveSplatPreference = .shared) { self.preference = preference }
    public var body: some View {
      Toggle(
        isOn: Binding(
          get: { preference.previewEnabled },
          set: { preference.previewEnabled = $0 })) { Image(systemName: "circle.hexagongrid.fill").accessibilityLabel("Live splat") }
      .accessibilityIdentifier("settings.liveSplat")
      if preference.previewEnabled {
        Picker(
          "Preview",
          selection: Binding(
            get: { preference.previewStyle }, set: { preference.previewStyle = $0 })
        ) {
          ForEach(ScanPreviewStyle.allCases, id: \.self) { style in
            Image(systemName: style == .discs ? "circle.dotted" : "sparkles").accessibilityLabel(style.rawValue).tag(style)
          }
        }.pickerStyle(.segmented).labelsHidden()
        Toggle(
          isOn: Binding(
            get: { preference.coverageColoursEnabled },
            set: { preference.coverageColoursEnabled = $0 })) { Image(systemName: "paintpalette").accessibilityLabel("Coverage colours") }
      }
    }
  }
#endif
