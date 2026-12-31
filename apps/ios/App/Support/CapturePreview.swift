#if canImport(UIKit) && canImport(AVFoundation)
  import AVFoundation
  import Foundation
  import ImageIO
  import UIKit

  // Save, the home button and multiple tiles can all request a poster in
  // one UI pass. Serialize Image I/O and drain intermediates before the next.
  private actor PosterWriter {
    static let shared = PosterWriter()

    func poster(directory: URL, thumbnail: URL) -> Data? {
      guard !Task.isCancelled else { return nil }
      let cache = thumbnail.deletingLastPathComponent()
      let still = directory.appendingPathComponent("still_00000000.jpg")
      return autoreleasepool {
        try? FileManager.default.createDirectory(at: cache, withIntermediateDirectories: true)
        let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
          kCGImageSourceThumbnailMaxPixelSize: 640, kCGImageSourceShouldCacheImmediately: true]
        if let saved = try? ScanMetadata.read(thumbnail, limit: 2 << 20),
          let source = CGImageSourceCreateWithData(saved as CFData, nil),
          CGImageSourceGetCount(source) == 1,
          let info = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let width = info[kCGImagePropertyPixelWidth] as? Int, (1...640).contains(width),
          let height = info[kCGImagePropertyPixelHeight] as? Int, (1...640).contains(height) {
          return saved
        }
        let read = [kCGImageSourceShouldCache: false] as CFDictionary
        guard FileManager.default.fileExists(atPath: still.path),
          let source = CGImageSourceCreateWithURL(still as CFURL, read), CGImageSourceGetCount(source) == 1,
          let info = CGImageSourceCopyPropertiesAtIndex(source, 0, read) as? [CFString: Any],
          let w = info[kCGImagePropertyPixelWidth] as? Int, (1...16384).contains(w),
          let h = info[kCGImagePropertyPixelHeight] as? Int, (1...16384).contains(h),
          w * h <= 64 << 20,
          let pixels = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary),
          let bytes = UIImage(cgImage: pixels, scale: 1, orientation: .right).jpegData(compressionQuality: 0.84)
        else { return nil }
        try? bytes.write(to: thumbnail, options: .atomic)
        return bytes
      }
    }
  }

  @MainActor enum CapturePreview {
    static func image(directory: URL, cache: Bool = true) async -> UIImage? {
      let thumbnail = ScanSidecars(capture: directory).directory.appendingPathComponent("poster.jpg")
      let data = cache ? await PosterWriter.shared.poster(directory: directory, thumbnail: thumbnail) : nil
      guard !Task.isCancelled else { return nil }
      if let data { return UIImage(data: data) }
      let video = directory.appendingPathComponent("rgb.mov")
      guard FileManager.default.fileExists(atPath: video.path) else { return nil }
      do {
        let generator = AVAssetImageGenerator(asset: AVURLAsset(url: video))
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: 640, height: 640)
        let result = try await generator.image(at: .zero)
        let image = UIImage(cgImage: result.image)
        if cache, let bytes = image.jpegData(compressionQuality: 0.84) {
          try? await Task.detached(priority: .utility) {
            try bytes.write(to: thumbnail, options: .atomic)
          }.value
        }
        return image
      } catch { return nil }
    }
  }
#endif
