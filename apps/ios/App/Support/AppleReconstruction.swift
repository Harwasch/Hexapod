#if os(iOS)
  import Capture
  import CoreImage
  import CoreMotion
  import CoreVideo
  import Foundation
  import ImageIO
  @preconcurrency import RealityKit

  extension ModelSamples {
    func sample(at index: Int, context: CIContext) throws -> PhotogrammetrySample {
      guard stills.indices.contains(index) else { throw CaptureError.invalidFrame }
      let still = stills[index]
      let frame = still.frame
      guard
        let image = CIImage(
          contentsOf: directory.appendingPathComponent(still.file),
          options: [.applyOrientationProperty: false]),
        image.extent.width == CGFloat(frame.imageWidth),
        image.extent.height == CGFloat(frame.imageHeight)
      else { throw CaptureError.invalidFile }
      var buffer: CVPixelBuffer?
      guard
        CVPixelBufferCreate(
          nil, frame.imageWidth, frame.imageHeight,
          kCVPixelFormatType_32BGRA, nil, &buffer) == kCVReturnSuccess, let buffer
      else { throw CaptureError.recordingFailed }
      context.render(image, to: buffer)
      var result = PhotogrammetrySample(id: index, image: buffer)
      let down = Self.gravity(frame)
      result.gravity = CMAcceleration(x: down.x, y: down.y, z: down.z)
      if let lens = lenses[index] {
        var exif: [String: Any] = [:]
        var tiff: [String: Any] = [:]
        exif[kCGImagePropertyExifFocalLength as String] = lens.focalLength
        exif[kCGImagePropertyExifFocalLenIn35mmFilm as String] = lens.equivalent35
        exif[kCGImagePropertyExifLensModel as String] = lens.lens
        tiff[kCGImagePropertyTIFFMake as String] = lens.make
        tiff[kCGImagePropertyTIFFModel as String] = lens.model
        tiff[kCGImagePropertyTIFFOrientation as String] = lens.orientation
        result.metadata = [
          kCGImagePropertyExifDictionary as String: exif,
          kCGImagePropertyTIFFDictionary as String: tiff,
        ]
      }
      // Camera is get-only. Keep poses and intrinsics indexed by this sample ID in stills.json.
      if let depth = depthMap(at: index) {
        var map: CVPixelBuffer?
        if CVPixelBufferCreate(
          nil, depth.width, depth.height, kCVPixelFormatType_DepthFloat32,
          nil, &map) == kCVReturnSuccess, let map,
          CVPixelBufferLockBaseAddress(map, []) == kCVReturnSuccess
        {
          defer { CVPixelBufferUnlockBaseAddress(map, []) }
          if let base = CVPixelBufferGetBaseAddress(map) {
            depth.values.withUnsafeBytes { bytes in
              guard let source = bytes.baseAddress else { return }
              for row in 0..<depth.height {
                base.advanced(by: row * CVPixelBufferGetBytesPerRow(map)).copyMemory(
                  from: source.advanced(by: row * depth.width * 4),
                  byteCount: depth.width * 4)
              }
            }
            result.depthDataMap = map
          }
        }
      }
      return result
    }
  }

  /// The only cross-task operation on the session is cancellation.
  private final class ReconstructionRun: @unchecked Sendable {
    private let session: PhotogrammetrySession
    private let lock = NSLock()
    private var cancelled = false
    init(_ session: PhotogrammetrySession) { self.session = session }

    func cancel() {
      lock.withLock { cancelled = true }
      session.cancel()
    }

    func process(
      directory: URL, output: URL,
      update: @escaping @Sendable (ModelUpdate) async -> Void
    ) async throws {
      var iterator = session.outputs.makeAsyncIterator()
      try lock.withLock {
        guard !cancelled else { throw CancellationError() }
        try session.process(requests: [.modelFile(url: output, detail: .reduced)])
      }
      var failure: (any Error)?
      var complete = false
      while let event = try await iterator.next() {
        switch event {
        case .requestProgress(_, let value): await update(.progress(value))
        case .invalidSample(let index, let reason):
          SessionJournal.note(.error(stage: "sample-\(index)", code: reason), in: directory)
          await update(.skipped(index))
        case .skippedSample(let index): await update(.skipped(index))
        case .requestError(_, let error): failure = error
        case .requestComplete(_, .modelFile(_)): complete = true
        case .processingCancelled: throw CancellationError()
        case .processingComplete:
          if let failure { throw failure }
          guard complete else { throw CaptureError.incomplete }
          return
        default: break
        }
      }
      throw CaptureError.incomplete
    }
  }

  struct AppleReconstruction: ModelRebuilding {
    func build(
      _ directory: URL, engine: ModelEngine,
      update: @escaping @Sendable (ModelUpdate) async -> Void
    ) async throws {
      #if targetEnvironment(simulator)
      throw CaptureError.unsupported
      #else
      guard #available(iOS 26.0, *), PhotogrammetrySession.isSupported else { throw CaptureError.unsupported }
      let files = ScanSidecars(capture: directory)
      let capacity = try files.directory.resourceValues(forKeys: [
        .volumeAvailableCapacityForImportantUsageKey
      ])
      if let bytes = capacity.volumeAvailableCapacityForImportantUsage, bytes < 512 * 1024 * 1024 {
        throw CocoaError(.fileWriteOutOfSpace)
      }
      let area = try engine == .area ? AreaInventory.materialize(directory) : nil
      let checkpoint = area?.appendingPathComponent("checkpoints") ?? files.checkpoints
      try FileManager.default.createDirectory(at: checkpoint, withIntermediateDirectories: true)
      var config = PhotogrammetrySession.Configuration(checkpointDirectory: checkpoint)
      config.isObjectMaskingEnabled = false
      let run: ReconstructionRun
      if let area {
        run = try ReconstructionRun(
          PhotogrammetrySession(
            input: area.appendingPathComponent("images"), configuration: config))
      } else {
        let inputs = try ModelSamples(directory)
        let context = CIContext(options: [.cacheIntermediates: false])
        let indices = inputs.indices(limit: PhotogrammetrySession.limits.maximumNumberOfInputImages)
        guard !indices.isEmpty else { throw CaptureError.incomplete }
        let selected = Set(indices)
        for i in inputs.stills.indices where !selected.contains(i) { await update(.skipped(i)) }
        let samples = indices.lazy.compactMap { index -> PhotogrammetrySample? in
          autoreleasepool {
            do { return try inputs.sample(at: index, context: context) } catch {
              SessionJournal.note(
                .error(stage: "sample-\(index)", code: ModelDiagnostics.reason(error)),
                in: directory)
              return nil
            }
          }
        }
        run = try ReconstructionRun(PhotogrammetrySession(input: samples, configuration: config))
      }
      try Task.checkCancellation()
      // Keep the outputs reader alive through asynchronous cancellation. A cancelled
      // iterator can end before the framework has released its camera/GPU resources.
      try await withTaskCancellationHandler {
        try await Task.detached(priority: .utility) {
          try await run.process(directory: directory, output: files.partial, update: update)
        }.value
      } onCancel: {
        run.cancel()
      }
      #endif
    }
  }
#endif
