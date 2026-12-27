import Capture

func shouldOfferScanPhoto(_ frame: Capture.CaptureFrame, model: Bool, recordVideo: Bool,
  server: Bool) -> Bool {
  server && !model && recordVideo && frame.depth != nil && frame.trackingState == "normal"
}

enum ModelStillEncoding {
  static let jpegQuality = 0.95
}

#if canImport(ARKit) && os(iOS)
  @preconcurrency import ARKit
  @preconcurrency import AVFoundation
  import CoreImage
  import CoreMedia
  import CoreVideo
  import ImageIO
  import PhoneTrain
  import Foundation

  /// ARFrame and pixel buffers are immutable snapshots. Only a reserved queue slot retains one.
  final class ScanFrame: @unchecked Sendable {
    let frame: ARFrame
    let exposure: CaptureExposure
    init(_ frame: ARFrame, exposure: CaptureExposure = CaptureExposure()) {
      self.frame = frame
      self.exposure = exposure
    }
  }
  enum ScanPacket: Sendable {
    case frame(ScanFrame)
    case location(CaptureLocation)
  }

  struct ScanDepth: @unchecked Sendable {
    let map: CVPixelBuffer
    let confidence: CVPixelBuffer?
    init(_ depth: ARDepthData) {
      map = depth.depthMap
      confidence = depth.confidenceMap
    }
    init(map: CVPixelBuffer, confidence: CVPixelBuffer) {
      self.map = map
      self.confidence = confidence
    }
  }
  /// Test seam uses the same codec/conversion/manifest path as ARFrame packets.
  struct ScanSample: @unchecked Sendable {
    let image: CVPixelBuffer
    let raw: ScanDepth?
    let timestamp: Double
    let transform: [Double], intrinsics: [Double]
    let tracking: String
    var lens = LensMetadata()
    var exposure = CaptureExposure()
    init(_ frame: ARFrame, exposure: CaptureExposure = CaptureExposure(), still: Bool = false) {
      self.exposure = exposure
      let exif = still ? frame.exifData : [:]
      lens = LensMetadata(
        focalLength: (exif[kCGImagePropertyExifFocalLength as String] as? NSNumber)?.doubleValue,
        equivalent35: (exif[kCGImagePropertyExifFocalLenIn35mmFilm as String] as? NSNumber)?.doubleValue,
        lens: exif[kCGImagePropertyExifLensModel as String] as? String,
        make: exif[kCGImagePropertyTIFFMake as String] as? String,
        model: exif[kCGImagePropertyTIFFModel as String] as? String,
        orientation: (exif[kCGImagePropertyOrientation as String] as? NSNumber)?.intValue)
      image = frame.capturedImage
      raw = frame.sceneDepth.map(ScanDepth.init)
      timestamp = frame.timestamp
      transform = (0..<4).flatMap { row in (0..<4).map { Double(frame.camera.transform[$0][row]) } }
      intrinsics = (0..<3).flatMap { row in (0..<3).map { Double(frame.camera.intrinsics[$0][row]) }
      }
      switch frame.camera.trackingState {
      case .normal: tracking = "normal"
      case .notAvailable: tracking = "notAvailable"
      case .limited(let reason): tracking = "limited:\(reason)"
      @unknown default: tracking = "notAvailable"
      }
    }
    init(image: CVPixelBuffer, depth: ScanDepth?, timestamp: Double) {
      self.image = image
      raw = depth
      self.timestamp = timestamp
      tracking = "normal"
      transform = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
      intrinsics = [32, 0, 16, 0, 32, 16, 0, 0, 1]
    }
  }

  /// Implementations must finish borrowing the camera frame before returning.
  protocol ScanPreviewSink: Sendable {
    func offer(_ frame: ARFrame, recording: Bool)
    func finish()
  }

  /// Order archive admission against Stop. Optional preview work never holds this lock.
  final class ScanIngress: @unchecked Sendable {
    let camera = CaptureCamera()
    private let lock = NSLock()
    private var uplink: ScanUplink?
    private var writer: BackgroundWriter<ScanPacket>?
    private var preview: (any ScanPreviewSink)?
    func attachPreview(_ sink: any ScanPreviewSink) {
      lock.withLock {
        if writer != nil { preview = sink } else { sink.finish() }
      }
    }
    private var cadence = CaptureCadence()
    private var timelineStarted = false
    private var missingDepth = 0, backpressure = 0
    private var journal: SessionJournal?
    private var interruptedDuringScan = false
    var wasInterrupted: Bool { lock.withLock { interruptedDuringScan } }
    var hasWriter: Bool { lock.withLock { writer != nil } }
    func noteInterruption(_ began: Bool) {
      let current = lock.withLock {
        if began, writer != nil { interruptedDuringScan = true }
        return journal
      }
      current?.record(.skipped(time: ProcessInfo.processInfo.systemUptime,
        reason: began ? "sessionInterrupted" : "sessionResumed"))
    }
    var readyForStill: Bool { lock.withLock { writer != nil && timelineStarted } }
    func beganTimeline() { lock.withLock { timelineStarted = true } }
    func start(_ writer: BackgroundWriter<ScanPacket>, video: Bool = true,
      journal: SessionJournal? = nil, uplink: ScanUplink? = nil) {
      lock.withLock {
        self.uplink = uplink
        self.writer = writer
        self.journal = journal
        interruptedDuringScan = false
        missingDepth = 0
        backpressure = 0
        timelineStarted = false
        cadence = CaptureCadence(framesPerSecond: video ? 15 : 5)
      }
    }
    func stop(error: String? = nil, keepPreview: Bool = false) {
      let snapshot = lock.withLock {
        let result = (journal, missingDepth, backpressure)
        if !keepPreview { preview?.finish(); preview = nil }
        writer = nil
        uplink = nil
        journal = nil
        return result
      }
      if let error { snapshot.0?.record(.error(stage: "session", code: error)) }
      snapshot.0?.record(.drops(depth: snapshot.1, backpressure: snapshot.2))
    }
    func offer(_ frame: ARFrame) {
      let (sink, recording): ((any ScanPreviewSink)?, Bool) = lock.withLock {
        if let writer, cadence.admit(frame.timestamp) {
          guard frame.sceneDepth?.confidenceMap != nil
          else {
            missingDepth += 1
            uplink?.budget.withLock { $0.droppedFrame() }
            return (preview, true)
          }
          let exposure = camera.exposure(frame)
          if !writer.submit(makeJob: { .frame(ScanFrame(frame, exposure: exposure)) }) {
            uplink?.budget.withLock { $0.droppedFrame() }
            backpressure += 1
            return (nil, true)
          }
        }
        return (preview, writer != nil)
      }
      sink?.offer(frame, recording: recording)
    }
    func location(_ fix: CaptureLocation) {
      lock.withLock { _ = writer?.submit { .location(fix) } }
    }
  }

  /// Borrow the original, immutable camera buffer. ARFrame exposes pixels here,
  /// so make a single JPEG directly from them, never from the HEVC stream.
  struct CameraPhoto: @unchecked Sendable {
    let image: CVPixelBuffer
    let frame: Capture.CaptureFrame

    func score(_ context: CIContext) throws -> Double {
      try CaptureDatasetBuilder.liveBlurScore(CIImage(cvPixelBuffer: image), context: context)
    }

    func jpeg(_ context: CIContext) -> Data? {
      guard let space = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
      let quality = CIImageRepresentationOption(
        rawValue: kCGImageDestinationLossyCompressionQuality as String)
      return context.jpegRepresentation(of: CIImage(cvPixelBuffer: image),
        colorSpace: space, options: [quality: 0.9])
    }
  }

  private actor CameraPhotoEncoder {
    private let context = CIContext(options: [.cacheIntermediates: false])
    private var picker = LivePhotoPicker<CameraPhoto>()

    func offer(_ photo: CameraPhoto, to live: LiveSegments) async {
      guard let rate = live.photoRate,
        let score = try? photo.score(context),
        let best = picker.offer(photo, time: photo.frame.timestamp,
          transform: photo.frame.transform, score: score, maxRate: rate),
        let jpeg = best.jpeg(context) else { return }
      await live.photo(best.frame, jpeg: jpeg)
    }
  }

  /// All codec, conversion and disk work is serialized here, away from MainActor.
  /// Any partial I/O/codec failure prevents manifest publication. Backpressure drops before work.
  actor ScanRecordingWorker {
    nonisolated let journal: SessionJournal
    private let bundle: CaptureBundleWriter
    private var stillError: (any Error)?
    private let directory: URL
    private var video: AVAssetWriter?
    private var input: AVAssetWriterInput?
    private var pixels: AVAssetWriterInputPixelBufferAdaptor?
    private var origin: Double?
    private(set) var index = 0
    private var width = 0, height = 0
    private var sizeGate = FrameSizeGate()
    private let model, recordVideo: Bool
    private var stillIndex = 0
    private var depthCadence = CaptureCadence(framesPerSecond: 5)
    private lazy var context = CIContext(options: [.cacheIntermediates: false])
    /// Finished members go up while recording, when the scan has a live room.
    private var photos: BackgroundWriter<CameraPhoto>?
    private var segments: LiveSegments?
    func upload(_ segments: LiveSegments?) { self.segments = segments }
    init(directory: URL, device: String, model: Bool = false, recordVideo: Bool = true) throws {
      self.model = model
      self.recordVideo = recordVideo
      self.directory = directory
      bundle = try CaptureBundleWriter(directory: directory, device: device)
      journal = try SessionJournal(directory, device: device, model: model, video: recordVideo)
    }
    static func create(
      directory: URL, device: String, model: Bool = false, recordVideo: Bool = true,
      target: UUID? = nil
    ) async throws -> ScanRecordingWorker {
      try await Task.detached {
        let worker = try ScanRecordingWorker(
          directory: directory, device: device, model: model, recordVideo: recordVideo)
        if let target {
          do { try ScanVisit(sceneID: target).save(directory) }
          catch { worker.journal.record(.error(stage: "place", code: ModelDiagnostics.reason(error))) }
        }
        return worker
      }
      .value
    }
    // A submitted preview can still be dropped by tracking or codec backpressure.
    // Signal only the append that actually establishes the still timestamp origin.
    func write(_ packet: ScanPacket) throws -> Bool {
      let starting = origin == nil
      switch packet {
      case .location(let fix):
        journal.location(fix, bundle: bundle)
      case .frame(let transfer): try append(ScanSample(transfer.frame, exposure: transfer.exposure))
      }
      return starting && origin != nil
    }
    // One reserved shutter slot independent of video backpressure. The
    // mesh queue waits for this acknowledgement before publishing colour.
    func store(_ sample: ScanSample, acceptedBlur: Double?) throws {
      if let stillError { throw stillError }
      if let acceptedBlur {
        do { try appendStill(sample, blur: acceptedBlur) }
        catch { stillError = error; throw error }
      }
      // Shutter depth and rejected JPEGs are supplementary replay data.
      journal.optional("shutterReplay") {
        var files: [RecordedFile] = []
        let raw = try depth(sample.raw, prefix: "shutter", files: &files)
        try journal.sensor(time: sample.timestamp, rejectedJPEG: acceptedBlur == nil ? jpeg(sample) : nil,
          width: raw?.width ?? 0, height: raw?.height ?? 0,
          depth: files.first?.data, confidence: files.count == 2 ? files.last?.data : nil)
      }
    }
    func appendStill(_ sample: ScanSample, blur: Double) throws {
      guard model, let origin, sample.timestamp >= origin else { throw CaptureError.invalidFrame }
      let metadata = Capture.CaptureFrame(
        index: stillIndex, timestamp: sample.timestamp - origin,
        transform: sample.transform, intrinsics: sample.intrinsics,
        imageWidth: CVPixelBufferGetWidth(sample.image),
        imageHeight: CVPixelBufferGetHeight(sample.image),
        trackingState: sample.tracking, exposure: sample.exposure)
      try bundle.appendStill(metadata, blurPixels: blur, jpeg: jpeg(sample))
      segments?.closed([String(format: "still_%08d.jpg", stillIndex)])
      journal.record(.calibration(index: stillIndex, exif: sample.lens))
      stillIndex += 1
    }
    private func jpeg(_ sample: ScanSample) throws -> Data {
      let quality = CIImageRepresentationOption(
        rawValue: kCGImageDestinationLossyCompressionQuality as String)
      guard let colorSpace = CGColorSpace(name: CGColorSpace.sRGB),
        let jpeg = context.jpegRepresentation(
          of: CIImage(cvPixelBuffer: sample.image),
          colorSpace: colorSpace,
          options: [quality: ModelStillEncoding.jpegQuality])
      else { throw CaptureError.recordingFailed }
      return jpeg
    }

    func append(_ frame: ScanSample) throws {
      let frameWidth = CVPixelBufferGetWidth(frame.image)
      let frameHeight = CVPixelBufferGetHeight(frame.image)
      if width == 0 {
        guard frame.tracking == "normal" else {
          journal.record(.skipped(time: frame.timestamp, reason: frame.tracking))
          return
        }
        // Trailing frames of a session re-run must not fix the size of the scan.
        guard sizeGate.admit(width: frameWidth, height: frameHeight) == .start else {
          journal.record(.skipped(time: frame.timestamp, reason: "settling"))
          return
        }
        width = frameWidth
        height = frameHeight
        if recordVideo {
          let writer = try AVAssetWriter(
            outputURL: directory.appendingPathComponent("rgb.mov"), fileType: .mov)
          let input = AVAssetWriterInput(
            mediaType: .video,
            outputSettings: CaptureVideoSettings(width: width, height: height).outputSettings)
          input.transform = CGAffineTransform(rotationAngle: .pi / 2)
          input.expectsMediaDataInRealTime = true
          input.mediaTimeScale = 1_000_000_000
          guard writer.canAdd(input) else { throw writer.error ?? ModelDiagnostics.VideoFailure.addInput }
          writer.add(input)
          writer.movieFragmentInterval = CMTime(seconds: 1, preferredTimescale: 600)
          pixels = AVAssetWriterInputPixelBufferAdaptor(
            assetWriterInput: input, sourcePixelBufferAttributes: nil)
          guard writer.startWriting() else { throw writer.error ?? ModelDiagnostics.VideoFailure.startWriting }
          writer.startSession(atSourceTime: .zero)
          video = writer
          self.input = input
        }
      }
      if recordVideo {
        guard let video, video.status == .writing, let input, pixels != nil else {
          throw video?.error ?? ModelDiagnostics.VideoFailure.writerStatus
        }
        // Drop the WHOLE packet before converting or appending either stream.
        guard input.isReadyForMoreMediaData else {
          segments?.uplink.budget.withLock { $0.droppedFrame() }
          journal.record(.skipped(time: frame.timestamp, reason: "codec"))
          return
        }
      }
      // A frame of another size is dropped, never fatal: capture must not fail on start.
      guard sizeGate.admit(width: frameWidth, height: frameHeight) == .write else {
        segments?.uplink.budget.withLock { $0.droppedFrame() }
        journal.record(.skipped(time: frame.timestamp, reason: "size \(frameWidth)x\(frameHeight)"))
        return
      }
      var files: [RecordedFile] = []
      let saveDepth = !model || !recordVideo || depthCadence.admit(frame.timestamp)
      // Depth is a sidecar: a frame whose depth cannot be saved keeps its video and pose.
      var raw: DepthReference?
      do { raw = try depth(saveDepth ? frame.raw : nil, prefix: "depth", files: &files) }
      catch {
        depthFailed(error)
        files = []
      }
      let timestamp = frame.timestamp - (origin ?? frame.timestamp)
      var metadata = Capture.CaptureFrame(
        index: index, timestamp: timestamp,
        transform: frame.transform, intrinsics: frame.intrinsics,
        imageWidth: width, imageHeight: height, trackingState: frame.tracking, depth: raw,
        exposure: frame.exposure)
      guard
        !recordVideo
          || pixels?.append(
            frame.image,
            withPresentationTime: CMTime(
              value: Int64((timestamp * 1e9).rounded()), timescale: 1_000_000_000)) == true
      else {
        throw video?.error ?? ModelDiagnostics.VideoFailure.appendPixel
      }
      do {
        for file in files { try file.data.write(to: directory.appendingPathComponent(file.name)) }
        try bundle.append(metadata)
      } catch where metadata.depth != nil {
        // The video frame is already in the movie, so its row must still reach the log.
        depthFailed(error)
        for file in files { try? FileManager.default.removeItem(at: directory.appendingPathComponent(file.name)) }
        files = []
        metadata.depth = nil
        try bundle.append(metadata)
      }
      // Named only once the frame that references them is in the log.
      segments?.closed(files.map(\.name))
      // Never wait on scoring, encoding or the network. Keep at most the
      // current scorer and one possible peak alive alongside the recorder.
      if let live = segments, shouldOfferScanPhoto(metadata, model: model, recordVideo: recordVideo,
        server: live.acceptsPhotos) {
        if photos == nil {
          let encoder = CameraPhotoEncoder()
          photos = BackgroundWriter(capacity: 1) { photo in await encoder.offer(photo, to: live) }
        }
        photos?.submit(CameraPhoto(image: frame.image, frame: metadata))
      }
      journal.record(.frame(index: index, time: frame.timestamp))
      origin = origin ?? frame.timestamp
      index += 1
    }
    /// Frames recorded without the depth they should have had; the scan goes on.
    private(set) var depthFailures = 0
    private func depthFailed(_ error: any Error) {
      depthFailures += 1
      // The first few name the cause in the journal; the rest are only counted.
      guard depthFailures <= 3 else { return }
      let code = ModelDiagnostics.reason(error)
      NSLog("Scan depth skipped %@", code)
      journal.record(.error(stage: "depth", code: code))
    }
    private func depth(_ depth: ScanDepth?, prefix: String, files: inout [RecordedFile]) throws
      -> DepthReference?
    {
      guard let depth else { return nil }
      let map = depth.map
      let w = CVPixelBufferGetWidth(map)
      let h = CVPixelBufferGetHeight(map)
      let name = String(format: "%@_%08d", prefix, index)
      let ref = DepthReference(file: name + DepthCodec.depth.suffix,
        confidence: name + DepthCodec.confidence.suffix, width: w, height: h)
      let values = try DepthCodec.depth.encode(map, width: w, height: h)
      files.append(.init(name: ref.file, data: values))
      if let confidence = depth.confidence {
        let mask = try DepthCodec.confidence.encode(confidence, width: w, height: h)
        files.append(.init(name: ref.confidence, data: mask))
      } else if prefix != "shutter" {
        throw CaptureError.invalidFrame
      }
      return ref
    }
    @discardableResult func finish(
      details: CaptureDetails?,
      settings: (CaptureVideoFormat?, CaptureExposureControl)? = nil,
      diagnostics: ModelDiagnostics? = nil,
      interrupted: Bool = false
    ) async throws -> Bool {
      if let stillError { throw stillError }
      if let video, video.status != .writing {
        throw video.error ?? ModelDiagnostics.VideoFailure.writerStatus
      }
      if try journal.discardInterruptedEmpty(interrupted: interrupted, frames: index, stills: stillIndex,
        cancelVideo: { video?.cancelWriting() }) {
        return false
      }
      if recordVideo { try await finishVideo() }
      if let details { journal.saveDetails(details, bundle: bundle) }
      if let (format, control) = settings {
        // The format is what ARKit was asked for; record it only if the frames match it.
        if let format, format.width == width, format.height == height {
          bundle.videoFormat = format
        }
        bundle.exposureControl = control
      }
      try journal.publish(bundle, model: model, video: recordVideo, failure: stillError)
      do { try diagnostics?.export(for: directory) }
      catch { SessionJournal.note(.error(stage: "diagnostics", code: ModelDiagnostics.reason(error)), in: directory) }
      return true
    }
    private func finishVideo() async throws {
      guard let video else { throw CaptureError.incomplete }
      guard video.status == .writing else { throw video.error ?? ModelDiagnostics.VideoFailure.writerStatus }
      guard index > 0 else { throw CaptureError.incomplete }
      input?.markAsFinished()
      await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
        video.finishWriting { c.resume() }
      }
      guard video.status == .completed else { throw video.error ?? ModelDiagnostics.VideoFailure.finishWriting }
      // Count finalized samples without decoding/copying pixels. A codec-side drop must
      // never publish a bundle that normalize would reject. The simulator test also decodes.
      let asset = AVURLAsset(url: directory.appendingPathComponent("rgb.mov"))
      guard let track = try await asset.loadTracks(withMediaType: .video).first else {
        throw CaptureError.incomplete
      }
      let reader = try AVAssetReader(asset: asset)
      let output = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
      output.alwaysCopiesSampleData = false
      guard reader.canAdd(output) else { throw reader.error ?? ModelDiagnostics.VideoFailure.addOutput }
      reader.add(output)
      guard reader.startReading() else { throw reader.error ?? ModelDiagnostics.VideoFailure.startReading }
      var samples = 0
      while let count = autoreleasepool(invoking: {
        output.copyNextSampleBuffer().map { CMSampleBufferGetNumSamples($0) }
      }) {
        samples += count
      }
      guard reader.status == .completed, samples == index else {
        throw reader.error ?? ModelDiagnostics.VideoFailure.sampleCount
      }
    }
    func preservePartialVideo() async {
      // cancelWriting can remove the output file. Keep any finalized fragments.
      if video?.status == .writing { try? await finishVideo() }
    }
  }
#endif
