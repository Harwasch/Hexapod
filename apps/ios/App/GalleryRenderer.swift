#if os(iOS)
  import LiveSplat
  @preconcurrency import Metal
  import UIKit
  import simd

  /// Called only from GalleryPreviews. A square picture fits both tile sizes.
  enum GalleryRenderer {
    static func draw(_ mesh: ScanMesh) -> Data? {
      autoreleasepool {
        let size = 640
        let descriptor = MTLTextureDescriptor.texture2DDescriptor(
          pixelFormat: .bgra8Unorm, width: size, height: size, mipmapped: false)
        descriptor.usage = .renderTarget
        descriptor.storageMode = .shared
        guard let device = MTLCreateSystemDefaultDevice(), let queue = device.makeCommandQueue(),
          let target = device.makeTexture(descriptor: descriptor),
          let renderer = try? ScanMeshRenderer(device: device, viewer: true),
          let buffers = ScanMeshBuffers(mesh, device: device),
          let command = queue.makeCommandBuffer() else { return nil }

        let camera = GalleryCamera.orbit(mesh.vertices)
        let p = camera.pose
        let pose = simd_float4x4(columns: (
          SIMD4(p[0], p[4], p[8], 0), SIMD4(p[1], p[5], p[9], 0),
          SIMD4(p[2], p[6], p[10], 0), SIMD4(p[3], p[7], p[11], 1)))
        let focal = GalleryCamera.focal
        let far = max(100, camera.distance * 3)
        let depth = far / (0.02 - far)
        let projection = simd_float4x4(columns: (
          SIMD4(focal, 0, 0, 0), SIMD4(0, focal, 0, 0),
          SIMD4(0, 0, depth, -1), SIMD4(0, 0, 0.02 * depth, 0)))
        let cuts = RoomCutaway(mesh: mesh).active(eye: SIMD3(p[3], p[7], p[11]), enabled: true)
        renderer.render(to: target, command: command, buffers: [buffers],
          projectionView: projection * pose.inverse, cuts: cuts)
        command.commit()
        command.waitUntilCompleted()

        let format = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
        guard command.status == .completed, let space = CGColorSpace(name: CGColorSpace.sRGB),
          let context = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
            bytesPerRow: size * 4, space: space, bitmapInfo: format),
          let pixels = context.data else { return nil }
        target.getBytes(pixels, bytesPerRow: size * 4, from: MTLRegionMake2D(0, 0, size, size), mipmapLevel: 0)
        guard let image = context.makeImage() else { return nil }
        return UIImage(cgImage: image).pngData()
      }
    }
  }
#endif
