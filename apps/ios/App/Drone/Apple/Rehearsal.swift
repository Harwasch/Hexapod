#if os(iOS) && canImport(SwiftUI)
  import DroneKit
  import DroneMission
  import DroneSimulated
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
    /// A finished scan to fly in. Nil: the made-up home.
    private let surface: (@Sendable () async throws -> ScannedSurface)?
    @Environment(\.dismiss) private var dismiss
    @State private var console: DroneConsole?
    @State private var failed = false
    /// How wide the widest free floor of this place is, in metres, when that is not enough.
    @State private var tight: Double?

    init(surface: (@Sendable () async throws -> ScannedSurface)? = nil) { self.surface = surface }

    var body: some View {
      if let console {
        DroneScreen(console: console)
      } else {
        ZStack {
          HexStyle.bg.ignoresSafeArea()
          if let tight {
            VStack(spacing: 10) {
              Text("Too little open floor").font(.instrument(.title, strong: true))
              Text(String(format: "%.1f m clear, %.1f m needed", 2 * tight, 2 * Self.room))
                .font(.instrument(.label)).foregroundStyle(HexStyle.mute)
            }
          } else if failed {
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

    /// Free floor the drone needs around it to take off.
    private static let room = 1.31

    private func prepare() async {
      (failed, tight) = (false, nil)
      let needed = Self.room
      do {
        let found = try await surface?()
        let ready = try await Task.detached(priority: .userInitiated) {
          guard let found else { return try Rehearsal(home: 2) }
          return try Rehearsal(SimulatedWorld(found, reach: needed))
        }.value
        guard !Task.isCancelled else { return }
        console = DroneConsole(ready)
      } catch ScannedPlaceError.tight(let reach) {
        tight = reach
      } catch {
        if !Task.isCancelled { failed = true }
      }
    }
  }
#endif
