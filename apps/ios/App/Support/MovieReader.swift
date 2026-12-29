#if canImport(AVFoundation)
  @preconcurrency import AVFoundation
  import CoreMedia
  import Foundation

  struct MovieReader: MovieSamples {
    func times(in movie: URL) async throws -> [Double] {
      do { return try await Self.read(movie) }
      catch let error as AVError where error.code == .diskFull {
        throw CocoaError(.fileWriteOutOfSpace)
      }
    }

    // Normal Stop logs AVFoundation's original error before recovery classifies it.
    static func read(_ movie: URL) async throws -> [Double] {
      // Read the asset timeline (including edits), not raw decode ticks. Completed
      // fragments are readable without a final duration or a writer completion.
      let asset = AVURLAsset(url: movie, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
      guard let track = try await asset.loadTracks(withMediaType: .video).first else {
        throw VideoRecovery.Failure.unreadableMovie
      }
      let reader = try AVAssetReader(asset: asset)
      let output = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
      output.alwaysCopiesSampleData = false
      guard reader.canAdd(output) else { throw reader.error ?? ModelDiagnostics.VideoFailure.addOutput }
      reader.add(output)
      guard reader.startReading() else { throw reader.error ?? ModelDiagnostics.VideoFailure.startReading }
      var result: [Double] = []
      while try autoreleasepool(invoking: { () throws -> Bool in
        guard let buffer = output.copyNextSampleBuffer() else { return false }
        for index in 0..<CMSampleBufferGetNumSamples(buffer) {
          var timing = CMSampleTimingInfo(duration: .invalid, presentationTimeStamp: .invalid,
            decodeTimeStamp: .invalid)
          guard CMSampleBufferGetSampleTimingInfo(buffer, at: index, timingInfoOut: &timing) == noErr,
            timing.presentationTimeStamp.isNumeric, result.count < 1_000_000
          else { throw VideoRecovery.Failure.invalidTimes }
          result.append(timing.presentationTimeStamp.seconds)
        }
        return true
      }) {}
      // A read failure can hide later samples. Don't publish a prefix as a complete movie.
      guard reader.status == .completed else { throw reader.error ?? ModelDiagnostics.VideoFailure.sampleCount }
      return result
    }
  }
#endif
