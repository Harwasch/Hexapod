#if os(iOS)
  import DroneSimulated
  import Foundation
  import ImageIO
  import LiveSplat
  import SwiftUI

  /// A development or TestFlight build, never the App Store's.
  enum TestBuild {
    static var active: Bool {
      #if DEBUG
        true
      #else
        Bundle.main.appStoreReceiptURL?.lastPathComponent == "sandboxReceipt"
      #endif
    }
  }

  /// The finished model of a place as the room a simulated drone flies in. Read on this phone at
  /// the moment of the flight, kept nowhere.
  enum PlaceFlight {
    /// Sharper than the drone's own pictures, and small in memory.
    private static let side = 2048

    static func surface(_ models: PlaceModels) async throws -> ScannedSurface {
      let files = try await PlaceModelStore.shared.files(models.feed, models.parts)
      return try await Task.detached(priority: .userInitiated) { try surface(files) }.value
    }

    private static func surface(_ files: [PlaceModelFile]) throws -> ScannedSurface {
      var whole = PlaceModelGeometry.Surface()
      var photos = [Photo?]()
      for file in files {
        try Task.checkCancellation()
        guard let bytes = ScanPreviewGeometry.mapped(file.url, limit: PlaceModelGeometry.limit),
          let part = PlaceModelGeometry.surface(bytes, pose: file.pose) else { throw LiveSplatError.unavailable }
        let first = Int32(photos.count)
        photos += part.pictures.map { Photo($0) }
        whole.corners += part.corners
        whole.spots += part.spots
        whole.picture += part.picture.map { $0 < 0 ? -1 : $0 + first }
      }
      let (spots, picture, all) = (whole.spots, whole.picture, photos)
      return ScannedSurface(corners: whole.corners) { i, s, t in
        guard picture[i] >= 0, let photo = all[Int(picture[i])] else { return 0x8a8a86 }
        let a = spots[3 * i], b = spots[3 * i + 1], c = spots[3 * i + 2]
        return photo.at(a + (b - a) * Float(s) + (c - a) * Float(t))
      }
    }

    private struct Photo: Sendable {
      let width, height: Int
      let pixels: [UInt8]

      init?(_ data: Data) {
        let options = [
          kCGImageSourceCreateThumbnailFromImageAlways: true,
          kCGImageSourceThumbnailMaxPixelSize: PlaceFlight.side,
        ] as CFDictionary
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
          let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options),
          let space = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
        let (w, h) = (image.width, image.height)
        var bytes = [UInt8](repeating: 0, count: w * h * 4)
        let drawn = bytes.withUnsafeMutableBytes { raw in
          guard let context = CGContext(data: raw.baseAddress, width: w, height: h, bitsPerComponent: 8,
            bytesPerRow: w * 4, space: space, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return false }
          context.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
          return true
        }
        guard drawn else { return nil }
        (width, height, pixels) = (w, h, bytes)
      }

      /// 0xRRGGBB. glTF counts from the top left, as the pixels do.
      func at(_ p: SIMD2<Float>) -> UInt32 {
        guard p.x.isFinite, p.y.isFinite else { return 0x8a8a86 }
        let x = min(width - 1, max(0, Int(max(0, min(1, p.x)) * Float(width))))
        let y = min(height - 1, max(0, Int(max(0, min(1, p.y)) * Float(height))))
        let k = 4 * (y * width + x)
        return UInt32(pixels[k]) << 16 | UInt32(pixels[k + 1]) << 8 | UInt32(pixels[k + 2])
      }
    }
  }
#endif
