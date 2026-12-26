import CZlib
import Foundation

#if canImport(Compression)
  import Compression
#endif

/// HXDP v1. Little-endian, row-major samples. Shuffle bytes, never load the
/// sensor values as floating point: even signalling NaN payloads must survive.
public enum DepthCodec: UInt8, Sendable {
  case depth = 1
  case confidence = 2

  public var suffix: String { self == .depth ? ".f32z" : ".u8z" }
  private var stride: Int { self == .depth ? 4 : 1 }
  private static let magic = Data("HXDP".utf8)

  private static func valid(width: Int, height: Int) -> Bool {
    (1...4096).contains(width) && (1...4096).contains(height)
  }

  private func header(width: Int, height: Int) throws -> Data {
    guard Self.valid(width: width, height: height) else {
      throw CaptureError.invalidFrame
    }
    var bytes = Self.magic
    bytes.append(contentsOf: [1, rawValue, self == .depth ? 1 : 0, 0])
    for n in [width, height] { bytes.append(contentsOf: [UInt8(n & 255), UInt8(n >> 8)]) }
    return bytes
  }

  /// Bound both reads and the encoder's destination, including incompressible input.
  public func limit(width: Int, height: Int) -> Int {
    guard Self.valid(width: width, height: height) else { return 0 }
    let size = width * height * stride
    return size + size / 8 + 128
  }

  public func encode(_ bytes: UnsafeRawBufferPointer, width: Int, height: Int, rowBytes: Int) throws
    -> Data
  {
    let header = try header(width: width, height: height)
    guard rowBytes >= width * stride, rowBytes <= bytes.count / height,
      let source = bytes.baseAddress?.assumingMemoryBound(to: UInt8.self)
    else { throw CaptureError.invalidFrame }
    let pixels = width * height
    var planes = [UInt8](repeating: 0, count: pixels * stride)
    for plane in 0..<stride {
      for y in 0..<height {
        let row = source.advanced(by: y * rowBytes + plane)
        let start = plane * pixels + y * width
        for x in 0..<width { planes[start + x] = row[x * stride] }
      }
    }
    var result = Data(count: limit(width: width, height: height))
    result.replaceSubrange(0..<header.count, with: header)
    let written = result.withUnsafeMutableBytes { (buffer: UnsafeMutableRawBufferPointer) -> Int in
      let dest = buffer.baseAddress!.advanced(by: header.count).assumingMemoryBound(to: UInt8.self)
      let capacity = buffer.count - header.count
      #if canImport(Compression)
        return compression_encode_buffer(
          dest, capacity, planes, planes.count, nil, COMPRESSION_ZLIB)
      #else
        return Int(hx_deflate(planes, UInt32(planes.count), dest, UInt32(capacity)))
      #endif
    }
    guard written > 0 else { throw CaptureError.recordingFailed }
    result.count = header.count + written
    return result
  }

  func inflate(_ data: Data, width: Int, height: Int) throws -> [UInt8] {
    let header = try header(width: width, height: height)
    guard data.starts(with: header), data.count > header.count,
      data.count <= limit(width: width, height: height)
    else { throw CaptureError.invalidFile }
    let size = width * height * stride
    var planes = [UInt8](repeating: 0, count: size + 1)
    let count = data.withUnsafeBytes { buffer in
      hx_inflate(
        buffer.bindMemory(to: UInt8.self).baseAddress! + header.count,
        UInt32(buffer.count - header.count), &planes, UInt32(size + 1))
    }
    guard count == size else { throw CaptureError.invalidFile }
    planes.removeLast()
    return planes
  }

  /// Unnamed shutter spans use the magic. Named members use their extension
  /// so arbitrary legacy float bits cannot be mistaken for a header.
  public static func metres(_ data: Data, width: Int, height: Int, name: String? = nil) throws
    -> [Float]
  {
    guard valid(width: width, height: height) else { throw CaptureError.invalidFrame }
    let n = width * height
    if name?.hasSuffix(depth.suffix) ?? data.starts(with: magic) {
      let bytes = try depth.inflate(data, width: width, height: height)
      return (0..<n).map { i in
        let low = UInt32(bytes[i]) | UInt32(bytes[i + n]) << 8
        let high = UInt32(bytes[i + 2 * n]) << 16 | UInt32(bytes[i + 3 * n]) << 24
        return Float(bitPattern: low | high)
      }
    }
    let fp32 = name?.hasSuffix(".f32") == true
    let step = fp32 ? 4 : 2
    guard data.count == n * step else { throw CaptureError.invalidFile }
    return data.withUnsafeBytes { bytes in
      (0..<n).map { i in
        if fp32 {
          let bits = bytes.loadUnaligned(fromByteOffset: i * step, as: UInt32.self)
          return Float(bitPattern: UInt32(littleEndian: bits))
        }
        let bits = bytes.loadUnaligned(fromByteOffset: i * step, as: UInt16.self)
        return Float(Float16(bitPattern: UInt16(littleEndian: bits)))
      }
    }
  }

  public static func mask(_ data: Data, width: Int, height: Int, name: String? = nil) throws
    -> [UInt8]
  {
    if name?.hasSuffix(confidence.suffix) ?? data.starts(with: magic) {
      return try confidence.inflate(data, width: width, height: height)
    }
    guard valid(width: width, height: height), data.count == width * height else {
      throw CaptureError.invalidFile
    }
    return Array(data)
  }
}

#if canImport(CoreVideo)
  import CoreVideo

  extension DepthCodec {
    /// Borrow one sensor buffer only for the duration of the encode.
    public func encode(_ buffer: CVPixelBuffer, width: Int, height: Int) throws -> Data {
      let format =
        self == .depth ? kCVPixelFormatType_DepthFloat32 : kCVPixelFormatType_OneComponent8
      guard CVPixelBufferGetPixelFormatType(buffer) == format,
        CVPixelBufferGetWidth(buffer) == width, CVPixelBufferGetHeight(buffer) == height,
        CVPixelBufferLockBaseAddress(buffer, .readOnly) == kCVReturnSuccess
      else { throw CaptureError.invalidFrame }
      defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
      guard let base = CVPixelBufferGetBaseAddress(buffer) else { throw CaptureError.invalidFrame }
      let stride = CVPixelBufferGetBytesPerRow(buffer)
      return try encode(
        UnsafeRawBufferPointer(start: base, count: stride * height),
        width: width, height: height, rowBytes: stride)
    }
  }
#endif
