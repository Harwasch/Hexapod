import Foundation

extension CapturePhase {
  var keepsScreenAwake: Bool { self == .idle || isBusy }
}

extension TrainingStage {
  var keepsScreenAwake: Bool {
    self == .preparing || self == .training || self == .settling
  }
}

/// The app has one timer. A camera and its training overlay can appear or
/// disappear in either order, so only the last release restores the old value.
@MainActor final class ScanIdleTimer {
  private let read: () -> Bool
  private let write: (Bool) -> Void
  private var owners = Set<UUID>()
  private var previous = false

  init(read: @escaping () -> Bool, write: @escaping (Bool) -> Void) {
    self.read = read
    self.write = write
  }

  func update(_ owner: UUID, requested: Bool, active: Bool) {
    guard requested && active else { release(owner); return }
    if owners.insert(owner).inserted && owners.count == 1 {
      previous = read()
      write(true)
    }
  }

  func release(_ owner: UUID) {
    if owners.remove(owner) != nil && owners.isEmpty { write(previous) }
  }
}

#if os(iOS)
  import SwiftUI
  import UIKit

  @MainActor private struct KeepScreenAwake: ViewModifier {
    static let timer = ScanIdleTimer(read: { UIApplication.shared.isIdleTimerDisabled },
      write: { UIApplication.shared.isIdleTimerDisabled = $0 })
    @Environment(\.scenePhase) private var phase
    @State private var owner = UUID()
    @State private var visible = false
    let requested: Bool

    func body(content: Content) -> some View {
      content
        .onAppear {
          visible = true
          Self.timer.update(owner, requested: requested, active: phase == .active)
        }
        .onChange(of: requested && phase == .active) { _, _ in
          Self.timer.update(owner, requested: requested, active: visible && phase == .active)
        }
        .onDisappear {
          visible = false
          Self.timer.release(owner)
        }
    }
  }

  extension View {
    @MainActor func keepScreenAwake(_ requested: Bool) -> some View {
      modifier(KeepScreenAwake(requested: requested))
    }
  }
#endif
