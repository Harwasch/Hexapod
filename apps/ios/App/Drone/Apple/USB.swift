#if os(iOS) && canImport(AVFoundation)
  import AVFoundation
  import CryptoKit
  import DroneKit
  import Foundation

  /// The file importer supplies security-scoped URLs; the console holds access for this call.
  /// No attempt is made to infer full-resolution calibration from the preview.
  struct DroneUSB: Sendable {
    let queue: DroneArchiveQueue
    let root: URL
    let device: String
    let simulated: Bool
    let lens: Lens

    func save(
      urls: [URL], log: [FlightSample], progress: @escaping @MainActor @Sendable (Double) -> Void,
      waiting: @escaping @MainActor @Sendable () -> Void
    ) async throws {
      guard (1...64).contains(urls.count), lens.calibrated else {
        throw DroneImportError.invalidMedia
      }
      let fm = FileManager.default
      let directory = root.appendingPathComponent(queue.scan.uuidString)
      let indexURL = directory.appendingPathComponent("clips.json")
      var clips = [RecordingIndex]()
      if fm.fileExists(atPath: indexURL.path) {
        clips = try JSONDecoder().decode([RecordingIndex].self, from: ScanMetadata.read(indexURL))
      } else {
        for url in urls {
          try Task.checkCancellation()
          let attrs = try url.resourceValues(forKeys: [
            .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey,
          ])
          guard url.isFileURL, attrs.isRegularFile == true, attrs.isSymbolicLink != true,
            let size = attrs.fileSize, size > 0
          else { throw DroneImportError.notLocal }
          let frames = try await inspect(url)
          let clip = try FrameIdentity.recording(
            file: url.lastPathComponent, bytes: Int64(size),
            sha256: digest(url), pts: frames.times, pictures: frames.pictures, log: log)
          clips.append(clip)
          await progress(0.3 * Double(clips.count) / Double(urls.count))
        }
        _ = try DroneImport.stage(
          scanID: queue.scan, log: log, media: clips, urls: urls, root: root
        ) { value in
          Task { @MainActor in progress(0.3 + 0.5 * value) }
        }
      }
      let result = try DroneImport.align(log: log, media: clips)
      if !fm.fileExists(atPath: directory.appendingPathComponent("capture.hexcap").path) {
        var ordered = [URL]()
        for proof in result.proofs {
          guard let clip = clips.first(where: { $0.sha256 == proof.sha256 }) else {
            throw DroneImportError.unmatched
          }
          let url = directory.appendingPathComponent(clip.file)
          guard try digest(url) == proof.sha256 else { throw DroneImportError.invalidMedia }
          ordered.append(url)
        }
        let temporary = directory.appendingPathComponent(UUID().uuidString + ".mov")
        defer { try? fm.removeItem(at: temporary) }
        try await concatenate(ordered, to: temporary)
        let output = try await inspect(temporary)
        guard output.times.count == result.matches.count else { throw DroneImportError.unmatched }
        var index = 0
        for proof in result.proofs {
          let start = output.times[index]
          for pts in proof.ptsUs {
            guard abs((output.times[index] - start) - (pts - proof.ptsUs[0])) <= 1 else {
              throw DroneImportError.unmatched
            }
            index += 1
          }
        }
        let frames = try DroneArchive.frames(
          matches: result.matches, times: output.times.map { Double($0) / 1e6 },
          width: output.width, height: output.height, lens: lens)
        try DroneArchive.publish(
          root: directory, movie: temporary, frames: frames, device: device, simulated: simulated)
      }
      await progress(1)
      await waiting()
      while true {
        try Task.checkCancellation()
        do {
          try await queue.upload(directory: directory, proofs: result.proofs)
          return
        } catch DroneImportError.metered {
          try await Task.sleep(for: .seconds(2))
        } catch let error as URLError
          where [.networkConnectionLost, .notConnectedToInternet, .dataNotAllowed].contains(
            error.code)
        {
          try await Task.sleep(for: .seconds(2))
        }
      }
    }

    private func digest(_ url: URL) throws -> String {
      let file = try FileHandle(forReadingFrom: url)
      defer { try? file.close() }
      var hash = SHA256()
      while let data = try file.read(upToCount: 1 << 20), !data.isEmpty {
        try Task.checkCancellation()
        hash.update(data: data)
      }
      return hash.finalize().map { String(format: "%02x", $0) }.joined()
    }

    private func inspect(_ url: URL) async throws -> (
      times: [Int], pictures: [UInt64?], width: Int, height: Int
    ) {
      let movie = AVURLAsset(url: url)
      guard let track = try await movie.loadTracks(withMediaType: .video).first else {
        throw DroneImportError.invalidMedia
      }
      let size = try await track.load(.naturalSize)
      guard (1...8192).contains(size.width), (1...8192).contains(size.height) else {
        throw DroneImportError.invalidMedia
      }
      let reader = try AVAssetReader(asset: movie)
      let output = AVAssetReaderTrackOutput(
        track: track,
        outputSettings: [
          kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA
        ])
      guard reader.canAdd(output) else { throw DroneImportError.invalidMedia }
      reader.add(output)
      guard reader.startReading() else { throw DroneImportError.invalidMedia }
      var times = [Int]()
      var pictures = [UInt64?]()
      while let buffer = output.copyNextSampleBuffer() {
        try Task.checkCancellation()
        let seconds = CMSampleBufferGetPresentationTimeStamp(buffer).seconds
        guard times.count < 250_000, (0...9e9).contains(seconds),
          let image = CMSampleBufferGetImageBuffer(buffer),
          CVPixelBufferGetPixelFormatType(image) == kCVPixelFormatType_32BGRA,
          CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
        else { throw DroneImportError.invalidMedia }
        defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(image)?.assumingMemoryBound(to: UInt8.self)
        else {
          throw DroneImportError.invalidMedia
        }
        let stride = CVPixelBufferGetBytesPerRow(image)
        pictures.append(
          FrameIdentity.signature(
            width: CVPixelBufferGetWidth(image), height: CVPixelBufferGetHeight(image)
          ) { x, y in
            let pixel = base.advanced(by: y * stride + x * 4)
            let (b, g, r) = (Int(pixel[0]), Int(pixel[1]), Int(pixel[2]))
            let sum: Int = 77 * r + 150 * g + 29 * b
            return UInt8(sum >> 8)
          })
        times.append(Int((seconds * 1e6).rounded()))
      }
      guard reader.status == .completed else { throw DroneImportError.invalidMedia }
      return (times, pictures, Int(size.width), Int(size.height))
    }

    private func concatenate(_ urls: [URL], to target: URL) async throws {
      let movie = AVMutableComposition()
      guard
        let dest = movie.addMutableTrack(
          withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)
      else { throw DroneImportError.invalidMedia }
      var time = CMTime.zero
      var size: CGSize?
      for url in urls {
        let asset = AVURLAsset(url: url)
        guard let source = try await asset.loadTracks(withMediaType: .video).first else {
          throw DroneImportError.invalidMedia
        }
        let dimensions = try await source.load(.naturalSize)
        guard size == nil || dimensions == size else { throw DroneImportError.invalidMedia }
        size = dimensions
        let range = try await source.load(.timeRange)
        try dest.insertTimeRange(range, of: source, at: time)
        time = CMTimeAdd(time, range.duration)
      }
      guard
        let export = AVAssetExportSession(asset: movie, presetName: AVAssetExportPresetPassthrough)
      else { throw DroneImportError.invalidMedia }
      try await export.export(to: target, as: .mov)
    }
  }
#endif
