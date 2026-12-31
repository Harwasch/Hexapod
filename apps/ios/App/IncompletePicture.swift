import AVFoundation
import Foundation
import SwiftUI
import UIKit

/// Read only this recording. Do not make a poster or start recovery here.
struct IncompletePicture: View {
  let directory: URL
  @State private var picture: CGImage?

  var body: some View {
    Group {
      if let picture {
        Image(decorative: picture, scale: 1).resizable().scaledToFit()
      } else {
        PlacePlaceholder(empty: true)
      }
    }
    .accessibilityElement(children: .ignore)
    .accessibilityLabel("Incomplete local scan").accessibilityIdentifier("capture.interrupted")
    .task(id: directory) {
      picture = nil
      let result = await Task.detached(priority: .utility) { [directory] in
        await Self.lastPicture(directory)
      }.value
      if !Task.isCancelled { picture = result }
    }
  }

  private nonisolated static func lastPicture(_ directory: URL) async -> CGImage? {
    guard let info = try? directory.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
      info.isDirectory == true, info.isSymbolicLink == false else { return nil }
    func readable(_ file: URL) -> Bool {
      guard let info = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]) else { return false }
      return info.isRegularFile == true && info.isSymbolicLink == false
    }
    let names = (try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? []
    for name in IncompleteMedia.stills(names) {
      let file = directory.appendingPathComponent(name)
      if readable(file), let image = ScanTurntableSource.still(file, size: 640) { return image }
    }
    let movie = directory.appendingPathComponent("rgb.mov")
    if readable(movie), let frame = await lastFrame(movie) { return frame }
    // Quarantine can have the same ID as a different recording in Captures.
    guard directory.deletingLastPathComponent().lastPathComponent == "Captures" else { return nil }
    let poster = ScanSidecars(capture: directory).directory.appendingPathComponent("poster.jpg")
    return readable(poster) ? ScanTurntableSource.still(poster, size: 640) : nil
  }

  private nonisolated static func lastFrame(_ movie: URL) async -> CGImage? {
    let asset = AVURLAsset(url: movie)
    let generator = AVAssetImageGenerator(asset: asset)
    generator.appliesPreferredTrackTransform = true
    generator.maximumSize = CGSize(width: 640, height: 640)
    if let duration = try? await asset.load(.duration), duration.seconds.isFinite, duration.seconds > 0 {
      let end = CMTime(seconds: max(0, duration.seconds - 1.0 / 600), preferredTimescale: 600)
      if let last = try? await generator.image(at: end) { return last.image }
    }
    return try? await generator.image(at: .zero).image
  }
}
