#if canImport(UIKit) && canImport(AVFoundation)
  import AVFoundation
  import Foundation
  import ImageIO
  import UIKit

  @MainActor enum CapturePreview {
    static func image(directory: URL) async -> UIImage? {
      let cache = ScanSidecars(capture: directory).directory
      let thumbnail = cache.appendingPathComponent("poster.jpg")
      let still = directory.appendingPathComponent("still_00000000.jpg")
      let data = await Task.detached(priority: .utility) { () -> Data? in
        if let saved = try? Data(contentsOf: thumbnail) { return saved }
        try? FileManager.default.createDirectory(at: cache, withIntermediateDirectories: true)
        let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
          kCGImageSourceThumbnailMaxPixelSize: 640, kCGImageSourceShouldCacheImmediately: true]
        guard FileManager.default.fileExists(atPath: still.path),
          let source = CGImageSourceCreateWithURL(still as CFURL, nil),
          let pixels = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary),
          let bytes = UIImage(cgImage: pixels, scale: 1, orientation: .right).jpegData(compressionQuality: 0.84)
        else { return nil }
        try? bytes.write(to: thumbnail, options: .atomic)
        return bytes
      }.value
      if let data { return UIImage(data: data) }
      do {
        let generator = AVAssetImageGenerator(
          asset: AVURLAsset(url: directory.appendingPathComponent("rgb.mov")))
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: 640, height: 640)
        let result = try await generator.image(at: .zero)
        let image = UIImage(cgImage: result.image)
        if let bytes = image.jpegData(compressionQuality: 0.84) {
          try? await Task.detached(priority: .utility) {
            try bytes.write(to: thumbnail, options: .atomic)
          }.value
        }
        return image
      } catch { return nil }
    }
  }
#endif
