#if os(iOS)
  import AVFoundation
  import Testing
  @testable import Voice

  extension Tag {
    @Tag static var appleOnly: Self
  }

  @Test(.tags(.appleOnly)) func converterSuppliesEachTapBufferOnlyOnce() throws {
    let format = try #require(AVAudioFormat(standardFormatWithSampleRate: 16_000, channels: 1))
    let bridge = try AudioBridge(source: format, target: format)
    for value: Float in [0.5, -0.5] {
      let input = try #require(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 64))
      input.frameLength = 64
      let channel = try #require(input.floatChannelData?[0])
      channel.update(repeating: value, count: 64)
      let output = try bridge.convert(input)
      #expect(output.frameLength == 64)
      #expect(output.floatChannelData?[0][0] == value)
    }
  }
#endif
