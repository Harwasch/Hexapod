import Foundation
import Globe

/// Only the server's capture ID addresses a published model or splat.
struct ViewerSource: Sendable {
  enum Format: String { case model = "model.glb", splat = "splat.ply" }
  let catalog: URL
  let format: Format
  var download: URL { catalog.appendingPathComponent(format.rawValue) }

  init?(capture: LocalCapture, api: URL?, remote: CatalogCaptureState?, fixture: Bool) {
    guard !fixture, let api else { return nil }
    let uploaded = capture.upload?.captureID.flatMap(UUID.init(uuidString:))
    let id: UUID
    if capture.isModel {
      guard remote?.modelProgress?.ready == true, let uploaded else { return nil }
      format = .model
      id = uploaded
    } else {
      guard let scan = (remote?.status == "complete" ? uploaded : nil) ?? capture.cloudSplat?.scanID
      else { return nil }
      format = .splat
      id = scan
    }
    catalog = api.appendingPathComponent("captures/\(id.uuidString)")
  }
}
