#if os(iOS)
  import Capture
  import CoreImage
  import CoreMotion
  import CoreVideo
  import Foundation
  import ImageIO
  import LiveSplat
  import simd
  @preconcurrency import RealityKit

  /// A single serial exporter takes ownership of the writer after Object Capture completes.
  final class AreaWriter: @unchecked Sendable {
    let directory: URL
    let journal: SessionJournal
    private let bundle: CaptureBundleWriter
    var originals: URL { directory.appendingPathComponent("originals") }
    var images: URL { originals.appendingPathComponent("images") }
    var checkpoints: URL { originals.appendingPathComponent("checkpoints") }

    init(directory: URL, device: String) throws {
      self.directory = directory
      bundle = try CaptureBundleWriter(directory: directory, device: device)
      journal = try SessionJournal(
        directory, device: device, model: true, video: false, engine: .area)
      for folder in [images, checkpoints] {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
      }
    }

    private static func pixels<T>(_ map: CVPixelBuffer?, _ format: OSType, as: T.Type) -> [T]? {
      guard let map, CVPixelBufferGetPixelFormatType(map) == format,
        CVPixelBufferLockBaseAddress(map, .readOnly) == kCVReturnSuccess
      else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(map, .readOnly) }
      guard let base = CVPixelBufferGetBaseAddress(map) else { return nil }
      let width = CVPixelBufferGetWidth(map)
      let height = CVPixelBufferGetHeight(map)
      var values: [T] = []
      values.reserveCapacity(width * height)
      for y in 0..<height {
        let row = base.advanced(by: y * CVPixelBufferGetBytesPerRow(map)).assumingMemoryBound(
          to: T.self)
        values.append(contentsOf: UnsafeBufferPointer(start: row, count: width))
      }
      return values
    }

    func publish(details: CaptureDetails, locations: [CaptureLocation]) async throws
      -> CaptureManifest
    {
      let inventory = try AreaInventory.freeze(directory)
      let area = try AreaInventory.materialize(directory)
      let context = CIContext(options: [.cacheIntermediates: false])
      var preview = AreaMesh()
      var first: Date?
      var previous: Date?
      var session: UUID?
      var index = 0
      let images = inventory.members.filter(\.image).sorted {
        $0.path.localizedStandardCompare($1.path) == .orderedAscending
      }
      for member in images {
        let url = area.appendingPathComponent(member.path)
        let sample: PhotogrammetrySample
        do { sample = try await PhotogrammetrySample(contentsOf: url) } catch {
          journal.record(.error(stage: member.file, code: ModelDiagnostics.reason(error)))
          continue
        }
        guard let camera = sample.camera, let id = sample.sessionID,
          session == nil || id == session,
          let date = sample.captureTime
            ?? (try? url.resourceValues(forKeys: [.creationDateKey]).creationDate),
          date > (previous ?? .distantPast)
        else {
          journal.record(
            .error(stage: member.file, code: "missing or inconsistent calibration/time"))
          continue
        }
        session = id
        first = first ?? date
        previous = date
        let transform = camera.transform
        let k = camera.intrinsics
        let frame = CaptureFrame(
          index: index, timestamp: date.timeIntervalSince(first ?? date),
          transform: (0..<4).flatMap { r in (0..<4).map { Double(transform[$0][r]) } },
          intrinsics: (0..<3).flatMap { r in (0..<3).map { Double(k[$0][r]) } },
          imageWidth: CVPixelBufferGetWidth(sample.image),
          imageHeight: CVPixelBufferGetHeight(sample.image),
          trackingState: "normal")
        try autoreleasepool {
          let quality = CIImageRepresentationOption(
            rawValue: kCGImageDestinationLossyCompressionQuality as String)
          guard let colorSpace = CGColorSpace(name: CGColorSpace.sRGB),
            let jpeg = context.jpegRepresentation(
              of: CIImage(cvPixelBuffer: sample.image),
              colorSpace: colorSpace,
              options: [quality: ModelStillEncoding.jpegQuality])
          else { throw CaptureError.recordingFailed }
          try bundle.appendArea(frame, original: member.file, jpeg: jpeg)
          if let map = sample.depthDataMap,
            let values = Self.pixels(map, kCVPixelFormatType_DepthFloat32, as: Float.self)
          {
            let mask = Self.pixels(
              sample.depthConfidenceMap, kCVPixelFormatType_OneComponent8, as: UInt8.self)
            preview.add(
              frame: frame, width: CVPixelBufferGetWidth(map), height: CVPixelBufferGetHeight(map),
              values: values, confidence: mask)
          }
          let gravity = sample.gravity.map { SIMD3($0.x, $0.y, $0.z) }
          journal.record(
            .areaSample(
              index: index, session: id, pass: sample.scanPassID,
              gravity: gravity, date: date, depth: sample.depthDataMap != nil))
        }
        index += 1
      }
      for fix in locations where fix.isValid { try bundle.appendLocation(fix) }
      if !preview.mesh.faces.isEmpty {
        let mesh = directory.appendingPathComponent("mesh.ply")
        try preview.mesh.encoded().write(to: mesh, options: .atomic)
        try FileManager.default.linkItem(at: mesh, to: ScanSidecars(capture: directory).meshURL)
      }
      try JSONEncoder().encode(details).write(
        to: directory.appendingPathComponent("capture-info.json"),
        options: .atomic)
      return try journal.publish(bundle, model: true, video: false)
    }
  }
#endif
