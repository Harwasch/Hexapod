#if os(iOS) && canImport(SwiftUI)
  import DroneKit
  import DroneMission
  import Foundation
  import SwiftUI
  import Voice

  extension DroneServices {
    /// No camera, no radio and no files. Only what a person does with the flight is real.
    static func rehearsing(_ rehearsal: Rehearsal) -> DroneServices {
      DroneServices(
        capture: { _ in rehearsal.place.room }, phone: { nil }, placement: { nil },
        holds: { true }, spot: { nil }, plan: { _, _ in .unclear(nil) }, voice: SpeechVoice(),
        mission: { flow, _ in rehearsal.place.mission(flow: flow) },
        save: { _, _, _, _ in })
    }
  }

  /// Gets the home ready, which takes a moment, and then opens the same screen as a real flight.
  struct RehearsalScreen: View {
    @Environment(\.dismiss) private var dismiss
    @State private var console: DroneConsole?
    @State private var failed = false

    var body: some View {
      if let console {
        DroneScreen(console: console)
      } else {
        ZStack {
          HexStyle.bg.ignoresSafeArea()
          if failed {
            Button("Try again") { Task { await prepare() } }.instrument()
          } else {
            ProgressView().tint(HexStyle.ink)
          }
          HStack {
            Button { dismiss() } label: { RoundIcon(symbol: "xmark") }.accessibilityLabel("Close")
            Spacer()
            SimulatedTag()
          }.padding(20).frame(maxHeight: .infinity, alignment: .top)
        }
        .foregroundStyle(HexStyle.ink).buttonStyle(.plain).preferredColorScheme(.dark)
        .task { await prepare() }
      }
    }

    private func prepare() async {
      failed = false
      let ready = await Task.detached(priority: .userInitiated) { try? Rehearsal(home: 2) }.value
      guard !Task.isCancelled else { return }
      if let ready { console = DroneConsole(ready) } else { failed = true }
    }
  }
#endif
