import Foundation

/// Only the server's capture ID addresses a published splat. Neither a
/// local UUID nor a successful upload by itself implies reconstruction.
struct ViewerSource: Sendable {
  let catalog: URL
  var glb: URL { catalog.appendingPathComponent("model.glb") }
  var ply: URL { catalog.appendingPathComponent("splat.ply") }
  init?(capture: LocalCapture, api: URL?, ready: Bool, fixture: Bool) {
    guard !fixture, let api,
      let id = (ready ? capture.upload?.captureID.flatMap(UUID.init(uuidString:)) : nil)
        ?? capture.cloudSplat?.scanID else { return nil }
    catalog = api.appendingPathComponent("captures/\(id.uuidString)")
  }
}
