import Foundation

public struct Transcript: Equatable, Sendable {
  public var text: String
  public var isFinal: Bool
  public init(text: String, isFinal: Bool) {
    self.text = text
    self.isFinal = isFinal
  }
}

public enum VoiceError: Error, Sendable { case permissionDenied, unavailable, interrupted }

/// Main-actor ownership includes microphone/session lifecycle and injected UI fakes.
@MainActor public protocol VoiceInput: AnyObject {
  var waveform: [Float] { get }
  func start() async throws -> AsyncThrowingStream<Transcript, Error>
  /// Ends input and drains final recognition results.
  func stop() async
  /// Discards the current utterance immediately.
  func cancel()
}

/// Speech results replace their volatile segment; final segments accumulate once.
public struct TranscriptAccumulator: Sendable {
  private var committed: [String] = []
  public private(set) var text = ""
  public init() {}
  public mutating func receive(_ result: Transcript) {
    let value = result.text.trimmingCharacters(in: .whitespacesAndNewlines)
    if result.isFinal && !value.isEmpty { committed.append(value) }
    text = (committed + (result.isFinal || value.isEmpty ? [] : [value])).joined(separator: " ")
  }
}

public extension VoiceInput {
  var waveform: [Float] { Array(repeating: 0, count: 14) }
}

/// One RMS reading per input buffer. No audio is retained or forwarded to UI code.
final class VoiceMeter: @unchecked Sendable {
  private let lock = NSLock()
  private var levels = Array(repeating: Float.zero, count: 14)
  private var cursor = 0

  func reset() {
    lock.withLock {
      for i in levels.indices { levels[i] = 0 }
      cursor = 0
    }
  }

  func receive(_ channel: UnsafePointer<Float>, frames: Int, stride: Int) {
    guard frames > 0, stride > 0 else { return }
    var energy: Float = 0
    for i in 0..<frames {
      let sample = channel[i * stride]
      if sample.isFinite { energy += sample * sample }
    }
    let level = min(1, (energy / Float(frames)).squareRoot().squareRoot())
    lock.withLock {
      levels[cursor] = level
      cursor = (cursor + 1) % levels.count
    }
  }

  func snapshot() -> [Float] {
    lock.withLock { Array(levels[cursor...]) + Array(levels[..<cursor]) }
  }
}
