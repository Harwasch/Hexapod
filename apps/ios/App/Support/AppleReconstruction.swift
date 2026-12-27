#if os(iOS)
  import AVFoundation
  import Capture
  import CoreVideo
  import Foundation
  import ImageIO
  import UniformTypeIdentifiers
  @preconcurrency import RealityKit

  extension ModelSamples {
    func encodeHEIC(_ index: Int, to url: URL) throws {
      try autoreleasepool {
        guard stills.indices.contains(index) else { throw CaptureError.invalidFrame }
        let still = stills[index]
        let frame = still.frame
        let jpeg = directory.appendingPathComponent(still.file)
        let options = [kCGImageSourceShouldCache: false] as CFDictionary
        // Bound even a malformed, internally consistent manifest to 64 MiB of RGBA.
        guard frame.imageWidth * frame.imageHeight <= 16_777_216,
          let source = CGImageSourceCreateWithURL(jpeg as CFURL, options),
          CGImageSourceGetCount(source) == 1, CGImageSourceGetStatus(source) == .statusComplete,
          let info = CGImageSourceCopyPropertiesAtIndex(source, 0, options) as? [CFString: Any],
          info[kCGImagePropertyPixelWidth] as? Int == frame.imageWidth,
          info[kCGImagePropertyPixelHeight] as? Int == frame.imageHeight,
          let image = CGImageSourceCreateImageAtIndex(source, 0, options),
          let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.heic.identifier as CFString, 1, nil)
        else { throw CaptureError.invalidFile }

        var exif = info[kCGImagePropertyExifDictionary] as? [CFString: Any] ?? [:]
        var tiff = info[kCGImagePropertyTIFFDictionary] as? [CFString: Any] ?? [:]
        if let seconds = frame.exposureDurationS, seconds > 0, seconds <= 1 {
          exif[kCGImagePropertyExifExposureTime] = seconds
        }
        if let iso = frame.iso, (1...65535).contains(iso) {
          exif[kCGImagePropertyExifISOSpeedRatings] = [Int(iso.rounded())]
        }
        let lens = lenses[index]
        if let value = lens?.focalLength, value > 0 { exif[kCGImagePropertyExifFocalLength] = value }
        if let value = lens?.equivalent35, (1...65535).contains(value) {
          exif[kCGImagePropertyExifFocalLenIn35mmFilm] = Int(value.rounded())
        }
        if let name = lens?.lens { exif[kCGImagePropertyExifLensModel] = name }
        if let make = lens?.make { tiff[kCGImagePropertyTIFFMake] = make }
        if let model = lens?.model { tiff[kCGImagePropertyTIFFModel] = model }
        var properties: [CFString: Any] = [
          kCGImagePropertyExifDictionary: exif, kCGImagePropertyTIFFDictionary: tiff,
          kCGImageDestinationLossyCompressionQuality: ModelStillEncoding.jpegQuality,
        ]
        if let orientation = lens?.orientation ?? (info[kCGImagePropertyOrientation] as? Int),
          (1...8).contains(orientation) { properties[kCGImagePropertyOrientation] = orientation }
        CGImageDestinationAddImage(destination, image, properties as CFDictionary)

        // Image I/O has a public auxiliary depth representation. There is no
        // documented Object Capture gravity writer. Preserve the original poses.
        if let map = depthMap(at: index) {
          let description: [CFString: Any] = [
            kCGImagePropertyPixelFormat: kCVPixelFormatType_DepthFloat32,
            kCGImagePropertyWidth: map.width, kCGImagePropertyHeight: map.height,
            kCGImagePropertyBytesPerRow: map.width * MemoryLayout<Float>.stride,
          ]
          let input: [AnyHashable: Any] = [
            kCGImageAuxiliaryDataInfoData as String: map.values.withUnsafeBytes { Data($0) },
            kCGImageAuxiliaryDataInfoDataDescription as String: description,
          ]
          let depth = try AVDepthData(fromDictionaryRepresentation: input)
          var type: NSString?
          guard let data = depth.dictionaryRepresentation(forAuxiliaryDataType: &type), let type
          else { throw CaptureError.invalidFrame }
          CGImageDestinationAddAuxiliaryDataInfo(destination, type as CFString, data as CFDictionary)
        }
        guard CGImageDestinationFinalize(destination) else { throw CaptureError.recordingFailed }
      }
    }
  }

  /// Own creation, request submission, iteration and cancellation on one actor.
  private actor ReconstructionRun {
    private var session: PhotogrammetrySession?
    private var cancelled = false

    func cancel() {
      cancelled = true
      session?.cancel()
    }

    func process(
      directory: URL, input: URL, checkpoint: URL, output: URL,
      update: @escaping @Sendable (ModelUpdate) async -> Void
    ) async throws {
      guard !cancelled else { throw CancellationError() }
      try PhoneModel.checkResources()
      var config = PhotogrammetrySession.Configuration(checkpointDirectory: checkpoint)
      config.isObjectMaskingEnabled = false
      let session = try PhotogrammetrySession(input: input, configuration: config)
      self.session = session
      defer { self.session = nil }
      var iterator = session.outputs.makeAsyncIterator()
      try session.process(requests: [.modelFile(url: output, detail: .reduced)])
      var failure: (any Error)?
      var complete = false
      while let event = try await iterator.next(isolation: self) {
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

  actor AppleReconstruction: ModelRebuilding {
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
      let input: URL
      if engine == .area {
        input = try AreaInventory.materialize(directory).appendingPathComponent("images")
      } else {
        let inputs = try ModelSamples(directory)
        let indices = inputs.indices(limit: PhotogrammetrySession.limits.maximumNumberOfInputImages)
        let selected = Set(indices)
        for i in inputs.stills.indices where !selected.contains(i) {
          try Task.checkCancellation()
          await update(.skipped(i))
        }
        input = try inputs.writeFolder(indices: indices) { index, url in
          try PhoneModel.checkResources()
          try inputs.encodeHEIC(index, to: url)
        }
      }
      // Never resume the old sequence session with a different input format.
      let checkpoint = input.deletingLastPathComponent().appendingPathComponent("checkpoints")
      try FileManager.default.createDirectory(at: checkpoint, withIntermediateDirectories: true)
      let info = try checkpoint.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
      guard info.isDirectory == true, info.isSymbolicLink != true else { throw CaptureError.invalidFile }
      try Task.checkCancellation()
      let run = ReconstructionRun()
      // The independent output reader must drain even if the caller is cancelled.
      try await withTaskCancellationHandler {
        try Task.checkCancellation()
        try await Task(priority: .utility) {
          try await run.process(directory: directory, input: input, checkpoint: checkpoint,
            output: files.partial, update: update)
        }.value
      } onCancel: {
        Task { await run.cancel() }
      }
      #endif
    }
  }
#endif
