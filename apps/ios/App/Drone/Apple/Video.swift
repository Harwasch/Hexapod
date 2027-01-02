#if os(iOS) && canImport(VideoToolbox)
  import CoreImage
  import DroneKit
  import Foundation
  import ImageIO
  import Synchronization
  import VideoToolbox

  actor PhoneHEVC: DroneDecoder {
    private var params = [Int: Data]()
    private var format: CMVideoFormatDescription?
    private var session: VTDecompressionSession?
    private var count: Int64 = 0
    private var needsKey = true

    func decode(_ unit: VideoUnit, lens: Lens) throws -> DecodedPicture? {
      guard unit.codec == .hevc, lens.usable, unit.receivedAt.isFinite,
        unit.receivedAt >= 0, let sample = HEVCSample(unit.annexB)
      else {
        needsKey = true
        return nil
      }
      count += 1
      if sample.parameters.contains(where: { params[$0.key] != $0.value }) {
        end()
        params.merge(sample.parameters) { _, new in new }
        needsKey = true
      }
      guard !sample.payload.isEmpty, unit.keyframe || !needsKey else { return nil }
      if session == nil { try configure() }
      guard let session, let format else { return nil }
      needsKey = true
      let length = sample.payload.count
      var block: CMBlockBuffer?
      guard
        CMBlockBufferCreateWithMemoryBlock(
          allocator: kCFAllocatorDefault, memoryBlock: nil,
          blockLength: length, blockAllocator: kCFAllocatorDefault, customBlockSource: nil,
          offsetToData: 0,
          dataLength: length, flags: 0, blockBufferOut: &block) == noErr, let block,
        sample.payload.withUnsafeBytes({ bytes in
          CMBlockBufferReplaceDataBytes(
            with: bytes.baseAddress!, blockBuffer: block,
            offsetIntoDestination: 0, dataLength: length)
        }) == noErr
      else { return nil }
      var buffer: CMSampleBuffer?
      var timing = CMSampleTimingInfo(
        duration: .invalid,
        presentationTimeStamp: CMTime(value: count, timescale: 30),
        decodeTimeStamp: .invalid)
      var size = length
      guard
        CMSampleBufferCreateReady(
          allocator: kCFAllocatorDefault, dataBuffer: block,
          formatDescription: format, sampleCount: 1, sampleTimingEntryCount: 1,
          sampleTimingArray: &timing,
          sampleSizeEntryCount: 1, sampleSizeArray: &size, sampleBufferOut: &buffer) == noErr,
        let buffer
      else { return nil }
      let result = Mutex<Pixels?>(nil)
      let status = VTDecompressionSessionDecodeFrame(
        session, sampleBuffer: buffer, flags: [],
        infoFlagsOut: nil
      ) { status, _, image, _, _ in
        guard status == noErr, let image else { return }
        let pixels = Pixels(image: image)
        result.withLock { $0 = pixels }
      }
      guard status == noErr, let pixels = result.withLock({ $0 }) else {
        // iOS ends the session off screen. The next key picture gets a new one.
        end()
        return nil
      }
      needsKey = false
      let time = unit.receivedAt
      return DecodedPicture(time: time) { Self.copy(pixels.image, time: time, lens: lens) }
    }

    /// The decoder writes a picture once, and nobody changes it afterwards.
    private struct Pixels: @unchecked Sendable { let image: CVPixelBuffer }

    private func end() {
      if let session { VTDecompressionSessionInvalidate(session) }
      session = nil
      format = nil
    }

    private func configure() throws {
      guard let v = params[32], let s = params[33], let p = params[34] else { return }
      var desc: CMFormatDescription?
      let result = v.withUnsafeBytes { a in
        s.withUnsafeBytes { b in
          p.withUnsafeBytes { c in
            let pointers = [a, b, c].map { $0.bindMemory(to: UInt8.self).baseAddress! }
            return CMVideoFormatDescriptionCreateFromHEVCParameterSets(
              allocator: kCFAllocatorDefault,
              parameterSetCount: 3, parameterSetPointers: pointers,
              parameterSetSizes: [v.count, s.count, p.count],
              nalUnitHeaderLength: 4, extensions: nil, formatDescriptionOut: &desc)
          }
        }
      }
      guard result == noErr, let desc else { throw DroneFailure.unsupported }
      let size = CMVideoFormatDescriptionGetDimensions(desc)
      guard imageSize(Int(size.width), Int(size.height)) else { throw DroneFailure.unsupported }
      let attributes = [kCVPixelBufferPixelFormatTypeKey: kCVPixelFormatType_32BGRA] as CFDictionary
      guard
        VTDecompressionSessionCreate(
          allocator: kCFAllocatorDefault, formatDescription: desc,
          decoderSpecification: nil, imageBufferAttributes: attributes, outputCallback: nil,
          decompressionSessionOut: &session) == noErr
      else { throw DroneFailure.unsupported }
      format = desc
    }

    private static func copy(_ image: CVPixelBuffer, time: Double, lens: Lens) -> CameraFrame? {
      let w = CVPixelBufferGetWidth(image)
      let h = CVPixelBufferGetHeight(image)
      guard imageSize(w, h), CVPixelBufferGetPixelFormatType(image) == kCVPixelFormatType_32BGRA,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
      else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard let base = CVPixelBufferGetBaseAddress(image)?.assumingMemoryBound(to: UInt8.self)
      else { return nil }
      var luma = [UInt8](repeating: 0, count: w * h)
      var rgb = [UInt8](repeating: 0, count: w * h * 3)
      for y in 0..<h {
        let row = base.advanced(by: y * CVPixelBufferGetBytesPerRow(image))
        for x in 0..<w {
          let i = y * w + x
          let r = row[4 * x + 2]
          let g = row[4 * x + 1]
          let b = row[4 * x]
          rgb[3 * i] = r
          rgb[3 * i + 1] = g
          rgb[3 * i + 2] = b
          let sum: Int = 77 * Int(r) + 150 * Int(g) + 29 * Int(b)
          luma[i] = UInt8(sum >> 8)
        }
      }
      return CameraFrame(time: time, width: w, height: h, luma: luma, rgb: rgb, lens: lens)
    }
  }

  extension CameraFrame {
    var cgImage: CGImage? {
      guard usable, let rgb, let provider = CGDataProvider(data: Data(rgb) as CFData) else {
        return nil
      }
      return CGImage(
        width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 24, bytesPerRow: width * 3,
        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: [], provider: provider, decode: nil,
        shouldInterpolate: true, intent: .defaultIntent)
    }

    static func previewJPEG(_ frame: CameraFrame, budget: Int) -> Data? {
      guard let source = frame.cgImage else { return nil }
      let context = CIContext()
      for width in [960, 640, 384] {
        let scale = min(1, CGFloat(width) / CGFloat(max(frame.width, frame.height)))
        let image = CIImage(cgImage: source).transformed(
          by: CGAffineTransform(scaleX: scale, y: scale))
        if let data = context.jpegRepresentation(
          of: image, colorSpace: CGColorSpaceCreateDeviceRGB(),
          options: [.init(rawValue: kCGImageDestinationLossyCompressionQuality as String): 0.64]),
          data.count <= budget
        {
          return data
        }
      }
      return nil
    }
  }
#endif
