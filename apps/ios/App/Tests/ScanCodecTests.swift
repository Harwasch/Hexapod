import Testing
@testable import AppSupport

@Test func modelStillsUseHighQualityJPEG() {
  #expect(ModelStillEncoding.jpegQuality == 0.95)
}

#if canImport(ARKit) && os(iOS)
  @preconcurrency import AVFoundation
  import Capture
  import CoreImage
  import CoreMedia
  import CoreMotion
  import CoreVideo
  @preconcurrency import RealityKit
  import Foundation
  import ImageIO

  @Test(.tags(.appleOnly)) func recordedHEVCFramesMatchJSONLAndDepthPackets() async throws {
    func buffer(_ format: OSType) throws -> CVPixelBuffer {
      var value: CVPixelBuffer?
      let status = CVPixelBufferCreate(nil, 32, 32, format, nil, &value)
      #expect(status == kCVReturnSuccess)
      let result = try #require(value)
      CVPixelBufferLockBaseAddress(result, [])
      defer { CVPixelBufferUnlockBaseAddress(result, []) }
      let base = try #require(CVPixelBufferGetBaseAddress(result))
      for row in 0..<32 {
        let address = base.advanced(by: row * CVPixelBufferGetBytesPerRow(result))
        if format == kCVPixelFormatType_DepthFloat32 {
          address.assumingMemoryBound(to: Float.self).initialize(repeating: 1, count: 32)
        } else {
          address.initializeMemory(
            as: UInt8.self, repeating: format == kCVPixelFormatType_OneComponent8 ? 2 : 128,
            count: CVPixelBufferGetBytesPerRow(result))
        }
      }
      return result
    }
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let worker = try await ScanRecordingWorker.create(
      directory: root, device: "synthetic-codec-test")
    let image = try buffer(kCVPixelFormatType_32BGRA)
    let depth = try RecordedDepth(
      map: buffer(kCVPixelFormatType_DepthFloat32),
      confidence: buffer(kCVPixelFormatType_OneComponent8))
    let camera = CameraPhoto(image: image, frame: CaptureFrame(
      index: 0, timestamp: 0, transform: [], intrinsics: [], imageWidth: 32,
      imageHeight: 32, trackingState: "normal"))
    let context = CIContext()
    #expect(try camera.score(context) == 0)
    let photo = try #require(camera.jpeg(context))
    let photoSource = try #require(CGImageSourceCreateWithData(photo as CFData, nil))
    let decodedPhoto = try #require(CGImageSourceCreateImageAtIndex(photoSource, 0, nil))
    #expect(decodedPhoto.width == 32 && decodedPhoto.height == 32)
    let modelRoot = root.deletingLastPathComponent().appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: modelRoot) }
    let model = try await ScanRecordingWorker.create(
      directory: modelRoot, device: "synthetic-still-test", model: true, recordVideo: false)
    let ingress = ScanIngress()
    ingress.start(BackgroundWriter<ScanPacket>(capacity: 1) { _ in }, video: false)
    #expect(!ingress.readyForStill)
    ingress.beganTimeline()
    #expect(ingress.readyForStill)
    ingress.stop()
    #expect(!ingress.readyForStill)
    // The writer locks its frame size after three matching frames.
    for timestamp in [9.8, 9.9, 10.0] {
      try await model.append(ScanSample(image: image, depth: depth, timestamp: timestamp))
    }
    var still = ScanSample(image: image, depth: depth, timestamp: 10.25)
    still.exposure = CaptureExposure(durationS: 0.002, iso: 100)
    try await model.store(still, acceptedBlur: 0.4)
    let shutter = CaptureFrame(
      index: 0, timestamp: still.timestamp, transform: still.transform, intrinsics: still.intrinsics,
      imageWidth: 32, imageHeight: 32, trackingState: still.tracking, exposure: still.exposure)
    model.journal.record(.result(StillResult(frame: shutter, edgePixels: 0.4, outcome: .accepted, gained: 1)))
    try await model.finish(details: nil)
    let rows = try JSONDecoder().decode([CaptureStill].self,
      from: Data(contentsOf: modelRoot.appendingPathComponent("stills.json")))
    let row = try #require(rows.first)
    #expect(row.frame.timestamp == 0.25 && row.frame.iso == 100 && row.blurPixels == 0.4)
    let inputs = try ModelSamples(modelRoot)
    let heic = modelRoot.deletingLastPathComponent().appendingPathComponent(UUID().uuidString + ".heic")
    defer { try? FileManager.default.removeItem(at: heic) }
    try inputs.encodeHEIC(0, to: heic)
    let encoded = try #require(CGImageSourceCreateWithURL(heic as CFURL, nil))
    let info = try #require(CGImageSourceCopyPropertiesAtIndex(encoded, 0, nil) as? [CFString: Any])
    let exif = try #require(info[kCGImagePropertyExifDictionary] as? [CFString: Any])
    #expect(exif[kCGImagePropertyExifISOSpeedRatings] as? [Int] == [100])
    let aux = try #require(CGImageSourceCopyAuxiliaryDataInfoAtIndex(encoded, 0,
      kCGImageAuxiliaryDataTypeDepth) as? [AnyHashable: Any])
    let measured = try AVDepthData(fromDictionaryRepresentation: aux).depthDataMap
    #expect(CVPixelBufferGetWidth(measured) == 32 && CVPixelBufferGetHeight(measured) == 32)
    let jpeg = try Data(contentsOf: modelRoot.appendingPathComponent(row.file))
    #expect(jpeg.starts(with: [0xff, 0xd8]))
    let source = try #require(CGImageSourceCreateWithData(jpeg as CFData, nil))
    let decodedStill = try #require(CGImageSourceCreateImageAtIndex(source, 0, nil))
    #expect(decodedStill.width == CVPixelBufferGetWidth(image))
    #expect(decodedStill.height == CVPixelBufferGetHeight(image))
    #expect((decodedStill.colorSpace?.name as String?) == (CGColorSpace.sRGB as String))
    #expect(!FileManager.default.fileExists(atPath: modelRoot.appendingPathComponent("rgb.mov").path))
    var cadence = CaptureCadence()
    for i in 0..<300 where cadence.admit(Double(i) / 60) {
      try await worker.append(ScanSample(image: image, depth: depth, timestamp: Double(i) / 60))
    }
    try await worker.finish(details: nil)
    let frames = try Data(contentsOf: root.appendingPathComponent("frames.jsonl")).split(
      separator: 10
    )
    .map { try JSONDecoder().decode(CaptureFrame.self, from: Data($0)) }
    #expect(!frames.isEmpty && frames.count <= 75)
    #expect(frames.map(\.index) == Array(0..<frames.count))
    let asset = AVURLAsset(url: root.appendingPathComponent("rgb.mov"))
    let tracks = try await asset.loadTracks(withMediaType: .video)
    let track = try #require(tracks.first)
    let reader = try AVAssetReader(asset: asset)
    let output = AVAssetReaderTrackOutput(
      track: track,
      outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA])
    reader.add(output)
    #expect(reader.startReading())
    var decoded = 0
    while let sample = output.copyNextSampleBuffer() {
      #expect(decoded < frames.count)
      if decoded < frames.count {
        let nanoseconds = CMTimeConvertScale(
          CMSampleBufferGetPresentationTimeStamp(sample), timescale: 1_000_000_000,
          method: .roundHalfAwayFromZero
        ).value
        #expect(nanoseconds == Int64((frames[decoded].timestamp * 1e9).rounded()))
      }
      decoded += 1
    }
    #expect(reader.status == .completed)
    #expect(decoded == frames.count)
    let manifest = try JSONDecoder().decode(
      CaptureManifest.self, from: Data(contentsOf: root.appendingPathComponent("manifest.json")))
    #expect(
      manifest.frameCount == decoded && manifest.depthFrameCount == decoded
        && manifest.smoothedDepthFrameCount == 0)
    let raw = try #require(frames.first?.depth)
    let values = try Data(contentsOf: root.appendingPathComponent(raw.file))
    #expect(raw.file.hasSuffix(".f32z") && raw.confidence.hasSuffix(".u8z"))
    #expect(try DepthCodec.metres(values, width: 32, height: 32) == Array(repeating: 1, count: 32 * 32))
    let mask = try Data(contentsOf: root.appendingPathComponent(raw.confidence))
    #expect(try DepthCodec.mask(mask, width: 32, height: 32) == Array(repeating: 2, count: 32 * 32))
  }

  /// Field bug (build 65): one depth frame the codec refused ended the whole scan a few
  /// seconds in. Depth is a sidecar; the video, poses and the saved scan must carry on.
  @Test(.tags(.appleOnly)) func unsavableDepthSkipsDepthAndKeepsRecording() async throws {
    func buffer(_ format: OSType, size: Int = 32) throws -> CVPixelBuffer {
      var value: CVPixelBuffer?
      #expect(CVPixelBufferCreate(nil, size, size, format, nil, &value) == kCVReturnSuccess)
      return try #require(value)
    }
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let worker = try await ScanRecordingWorker.create(directory: root, device: "bad-depth-test")
    let image = try buffer(kCVPixelFormatType_32BGRA)
    let good = try RecordedDepth(
      map: buffer(kCVPixelFormatType_DepthFloat32), confidence: buffer(kCVPixelFormatType_OneComponent8))
    // A confidence map the codec refuses (wrong format), and one of another size.
    let bad = [
      try RecordedDepth(map: buffer(kCVPixelFormatType_DepthFloat32), confidence: buffer(kCVPixelFormatType_32BGRA)),
      try RecordedDepth(
        map: buffer(kCVPixelFormatType_DepthFloat32), confidence: buffer(kCVPixelFormatType_OneComponent8, size: 16)),
    ]
    var cadence = CaptureCadence()
    var offered = 0
    for i in 0..<120 where cadence.admit(Double(i) / 60) {
      let depth = offered >= 3 && offered % 2 == 1 ? bad[offered / 2 % 2] : good
      try await worker.append(ScanSample(image: image, depth: depth, timestamp: Double(i) / 60))
      offered += 1
    }
    #expect(await worker.depthFailures > 0)
    try await worker.finish(details: nil)
    let manifest = try JSONDecoder().decode(
      CaptureManifest.self, from: Data(contentsOf: root.appendingPathComponent("manifest.json")))
    #expect(manifest.frameCount > 0 && manifest.depthFrameCount > 0)
    #expect(manifest.depthFrameCount < manifest.frameCount)
    let frames = try Data(contentsOf: root.appendingPathComponent("frames.jsonl")).split(separator: 10)
      .map { try JSONDecoder().decode(CaptureFrame.self, from: Data($0)) }
    #expect(frames.count == manifest.frameCount)
    for frame in frames { if let depth = frame.depth {
      #expect(FileManager.default.fileExists(atPath: root.appendingPathComponent(depth.confidence).path))
    } }
  }
#endif

#if os(iOS) && targetEnvironment(simulator)
  import Darwin

  /// The phone sends 4 MiB ranges of the movie while it is still being written, and after
  /// Stop sends again only those whose hash changed. So closing the file must leave them alone,
  /// except around the first fragment (measured: the first 2 of 16). Same writer, container and one-second fragments
  /// as the recorder, fed ready-made samples of the phone's size: the simulator encodes HEVC
  /// too slowly, and closing rewrites the container, not the samples.
  @Test(.tags(.appleOnly)) func closingTheMovieKeepsThePiecesAlreadySent() async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: directory) }
    let url = directory.appendingPathComponent("rgb.mov")
    let writer = try AVAssetWriter(outputURL: url, fileType: .mov)
    var described: CMFormatDescription?
    #expect(CMVideoFormatDescriptionCreate(allocator: nil, codecType: kCMVideoCodecType_JPEG,
      width: 1920, height: 1080, extensions: nil, formatDescriptionOut: &described) == noErr)
    let format = try #require(described)
    let input = AVAssetWriterInput(mediaType: .video, outputSettings: nil, sourceFormatHint: format)
    input.expectsMediaDataInRealTime = true
    input.mediaTimeScale = 1_000_000_000
    try #require(writer.canAdd(input), "Cannot add the video input")
    writer.add(input)
    writer.movieFragmentInterval = CMTime(seconds: 1, preferredTimescale: 600)
    guard writer.startWriting() else { throw writer.error ?? CaptureError.recordingFailed }
    writer.startSession(atSourceTime: .zero)
    // 59 Mbit/s at 15 frames a second, as measured on a real scan.
    var size = 490_000
    var bytes = [UInt8](repeating: 0, count: size)
    let deadline = ContinuousClock.now + .seconds(120)
    var copies: [MoviePiece] = []
    for i in 0..<300 {
      while !input.isReadyForMoreMediaData {
        guard writer.status == .writing, ContinuousClock.now < deadline else {
          print("MEASURED movie pieces: stuck at frame \(i) with \(copies.count) pieces, \(writer.status.rawValue)")
          throw writer.error ?? CaptureError.recordingFailed
        }
        try await Task.sleep(for: .milliseconds(5))
      }
      try autoreleasepool {
        arc4random_buf(&bytes, size)
        var block: CMBlockBuffer?
        #expect(CMBlockBufferCreateWithMemoryBlock(allocator: nil, memoryBlock: nil, blockLength: size,
          blockAllocator: nil, customBlockSource: nil, offsetToData: 0, dataLength: size,
          flags: kCMBlockBufferAssureMemoryNowFlag, blockBufferOut: &block) == noErr)
        let data = try #require(block)
        #expect(CMBlockBufferReplaceDataBytes(with: bytes, blockBuffer: data,
          offsetIntoDestination: 0, dataLength: size) == noErr)
        var timing = CMSampleTimingInfo(duration: CMTime(value: 1, timescale: 15),
          presentationTimeStamp: CMTime(value: Int64(i), timescale: 15), decodeTimeStamp: .invalid)
        var made: CMSampleBuffer?
        #expect(CMSampleBufferCreateReady(allocator: nil, dataBuffer: data, formatDescription: format,
          sampleCount: 1, sampleTimingEntryCount: 1, sampleTimingArray: &timing,
          sampleSizeEntryCount: 1, sampleSizeArray: &size, sampleBufferOut: &made) == noErr)
        guard input.append(try #require(made)) else {
          throw writer.error ?? CaptureError.recordingFailed
        }
        let movie = try FileHandle(forReadingFrom: url)
        defer { try? movie.close() }
        let length = try movie.seekToEnd()
        while UInt64(copies.count) < MoviePiece.readyCount(length: length) {
          let part = MoviePiece(index: UInt64(copies.count), length: length)
          try part.read(from: movie).write(to: directory.appendingPathComponent(part.name))
          copies.append(part)
        }
      }
      if copies.count >= 16 { break }
    }
    // A killed recording has only the fragments already on disk. Probe a
    // snapshot before finishing, so the writer cannot patch its header.
    let partial = directory.appendingPathComponent("unfinished.mov")
    try FileManager.default.copyItem(at: url, to: partial)
    input.markAsFinished()
    await writer.finishWriting()
    let times = try await MovieReader().times(in: partial).sorted()
    #expect(!times.isEmpty)
    for (index, time) in times.enumerated() {
      #expect(abs(time - Double(index) / 15) <= 0.001)
    }
    guard writer.status == .completed else { throw writer.error ?? CaptureError.recordingFailed }
    try #require(copies.count > 2, "Too few flushed pieces observed while writing")
    let movie = try FileHandle(forReadingFrom: url)
    defer { try? movie.close() }
    let length = try movie.seekToEnd()
    var changed: [UInt64] = []
    for piece in copies {
      let live = try Data(contentsOf: directory.appendingPathComponent(piece.name))
      let kept = piece.offset + piece.bytes <= length ? try piece.read(from: movie) == live : false
      if !kept { changed.append(piece.offset / MoviePiece.size) }
    }
    print("MEASURED movie pieces: \(copies.count) sent while writing, changed by closing: \(changed)")
    #expect(changed.allSatisfy { $0 < 2 })
  }
#endif
