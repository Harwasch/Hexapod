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
        try? FileManager.default.createDirectory(at: cache, withIntermediateDirectories: true)
        let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
          kCGImageSourceThumbnailMaxPixelSize: 640, kCGImageSourceShouldCacheImmediately: true]
        if let saved = try? ScanMetadata.read(thumbnail, limit: 2 << 20),
          let source = CGImageSourceCreateWithData(saved as CFData, nil),
          CGImageSourceGetCount(source) > 0,
          let info = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let width = info[kCGImagePropertyPixelWidth] as? Int, (1...640).contains(width),
          let height = info[kCGImagePropertyPixelHeight] as? Int, (1...640).contains(height) {
          return saved
        }
        guard FileManager.default.fileExists(atPath: still.path),
          let source = CGImageSourceCreateWithURL(still as CFURL, nil), CGImageSourceGetCount(source) > 0,
          let pixels = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary),
          let bytes = UIImage(cgImage: pixels, scale: 1, orientation: .right).jpegData(compressionQuality: 0.84)
        else { return nil }
        try? bytes.write(to: thumbnail, options: .atomic)
        return bytes
      }.value
      if let data { return UIImage(data: data) }
      let video = directory.appendingPathComponent("rgb.mov")
      guard FileManager.default.fileExists(atPath: video.path) else { return nil }
      do {
        let generator = AVAssetImageGenerator(asset: AVURLAsset(url: video))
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
