import Foundation

extension DroneEntry {
  /// Hold the work behind a tap. Check again if a preference or recording changes
  /// between drawing the camera controls and receiving the tap.
  @MainActor static func cameraAction(
    in defaults: UserDefaults = .standard,
    available: @escaping @MainActor () -> Bool,
    open: @escaping @MainActor () -> Void
  ) -> (@MainActor () -> Void)? {
    guard visible(in: defaults, recording: !available()) else { return nil }
    return {
      guard visible(in: defaults, recording: !available()) else { return }
      open()
    }
  }
}
