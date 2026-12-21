#if canImport(LiveKit) && canImport(ARKit) && os(iOS)
  import CoreGraphics
  import CoreImage
  import CoreVideo
  import Foundation
  import ImageIO
  import LiveKit
  import LiveLink
  import simd

  func nowMS() -> UInt64 { UInt64(Date().timeIntervalSince1970 * 1000) }

  // Delegate callbacks can arrive on any thread. Only the pin crosses into the frame loop.
  private final class Controls: NSObject, RoomDelegate, @unchecked Sendable {
    struct Pin: Decodable {
      let sensorId: String
      let level: Level?
    }
    struct Ping: Decodable { let sent: UInt64 }
    let sensor: String
    private let lock = NSLock()
    private var requested: Level?
    var pin: Level? { lock.withLock { requested } }
    init(sensor: String) { self.sensor = sensor }
    func room(
      _ room: Room, participant: RemoteParticipant?, didReceiveData data: Data,
      forTopic topic: String, encryptionType: EncryptionType
    ) {
      guard let identity = participant?.identity else { return }
      let viewer = identity.stringValue.hasPrefix("viewer:")
      if viewer, topic == "pin", let value = try? JSONDecoder().decode(Pin.self, from: data),
        value.sensorId == sensor
      {
        lock.withLock { requested = value.level }
      }
      if topic == "ping", viewer || identity.stringValue.hasPrefix("worker:"),
        let ping = try? JSONDecoder().decode(Ping.self, from: data),
        let reply = try? JSONEncoder().encode(["sent": ping.sent, "remote": nowMS()])
      {
        Task {
          let options = DataPublishOptions(destinationIdentities: [identity], topic: "pong")
          try? await room.localParticipant.publish(data: reply, options: options)
        }
      }
    }
  }

  // One consumer per scan. Dropping a preview never backpressures the archive writer.
  enum RoomPublisher {
    private struct Suggestion: Decodable { let sceneId: UUID, thumbnail: Data }
    private struct Grant: Decodable {
      let url, token, identity: String
      let sceneId: UUID
      let pose: [Float]?
      let result: String?
      let suggestion: Suggestion?

      var alignment: simd_float4x4 {
        guard let p = pose, p.count == 7 else { return matrix_identity_float4x4 }
        var m = simd_float4x4(simd_quatf(ix: p[3], iy: p[4], iz: p[5], r: p[6]).normalized)
        m.columns.3 = SIMD4(p[0], p[1], p[2], 1)
        return m
      }
    }

    private static func sample(_ frame: RoomFrame, context: CIContext) -> PlaceFrame? {
      let quality = CIImageRepresentationOption(
        rawValue: kCGImageDestinationLossyCompressionQuality as String)
      guard let packet = frame.depth, let image = frame.image,
        let space = CGColorSpace(name: CGColorSpace.sRGB),
        let jpeg = context.jpegRepresentation(of: CIImage(cvPixelBuffer: image.pixels),
          colorSpace: space, options: [quality: 0.88]) else { return nil }
      let p = frame.transform.columns.3
      let q = simd_quatf(frame.transform).vector
      return PlaceFrame(pose: [p.x, p.y, p.z, q.x, q.y, q.z, q.w], timing: frame.timing,
        depth: packet, jpeg: jpeg)
    }

    private static func grant(_ request: URLRequest, expected: Int) async throws -> Grant {
      let (body, response) = try await URLSession.shared.data(for: request)
      guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
      guard http.statusCode == expected else { throw RoomResponseError(status: http.statusCode) }
      return try JSONDecoder().decode(Grant.self, from: body)
    }

    private static func match(
      _ initial: URLRequest, scanID: UUID, evidence: inout PlaceRequest
    ) async throws -> Grant {
      var request = initial
      request.url = initial.url?.appendingPathComponent(scanID.uuidString + "/match")
      for _ in 0..<2 {
        try Task.checkCancellation()
        request.httpBody = try JSONEncoder().encode(evidence)
        let reply = try await grant(request, expected: 200)
        guard let choice = reply.suggestion else { return reply }
        try Task.checkCancellation()
        await RoomActivity.shared.suggest(scanID, scene: choice.sceneId)
        await evidence.decide(sceneID: choice.sceneId) {
          await PlacePrompt.shared.ask(choice.thumbnail, for: scanID)
        }
      }
      throw URLError(.cannotParseResponse)
    }

    @MainActor static func start(
      scanID: UUID, ingress: ScanIngress, directory: URL, target: UUID?,
      location: @escaping @MainActor @Sendable () -> PlaceLocation?
    ) -> Task<Void, Never>? {
      let config = ServiceConfiguration(defaults: .standard)
      guard let root = config.sceneRoot else { return nil }
      let preview = RoomPreview()
      let stream = ScanPreferences.enabled(ScanPreferences.stream)
      let automatic = ScanPreferences.enabled(ScanPreferences.join)
      RoomActivity.shared.begin(scanID)
      PlacePrompt.shared.begin(scanID)
      ingress.attachPreview(preview)
      return Task.detached(priority: .utility) {
        defer { preview.finish() }
        var request = URLRequest(url: root.appendingPathComponent("phone"))
        request.httpMethod = "POST"
        request.timeoutInterval = 10
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let token = config.writeToken
        if !token.isEmpty {
          request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        }
        let context = CIContext(options: [.cacheIntermediates: false])
        var burst = PlaceRequest(location: await location())
        burst.choice = target?.uuidString ?? (automatic ? nil : "new")
        let began: Double
        do {
          guard let first = await preview.next(.place(after: 0)) else { return }
          began = first.timestamp
          if let view = sample(first, context: context) { burst.keyframes.append(view) }
        }
        var collected = false
        await RoomStartRetry.run(sleep: { delay in
          if stream { await RoomActivity.shared.update(scanID, streaming: false) }
          try await Task.sleep(for: delay)
        }, resolve: {
          if request.httpBody == nil { request.httpBody = try burst.start(scanID) }
          // Re-admission with the same UUID recovers a committed grant after
          // a lost reply, even if the failure occurred after publication.
          var final = try await grant(request, expected: 201)
          guard config.acceptsRoom(final.url) else { throw RoomLocalError.invalidGrant }
          if final.result == "pending" {
            if !collected {
              var next = began + Double(burst.keyframes.count) * 1.3
              while burst.keyframes.count < 3, let frame = await preview.next(.place(after: next)) {
                guard frame.recording else { break }
                if let view = sample(frame, context: context) {
                  burst.keyframes.append(view)
                  next = frame.timestamp + 1.3
                } else { next = frame.timestamp + 0.2 }
                if frame.timestamp >= began + 2.6 { break }
              }
              burst.location = await location() ?? burst.location
              collected = true
            }
            final = try await match(request, scanID: scanID, evidence: &burst)
          }
          try Task.checkCancellation()
          guard config.acceptsRoom(final.url), final.result != "pending" else {
            throw RoomLocalError.invalidGrant
          }
          try? ScanVisit(sceneID: final.sceneId).save(directory)
          return final
        }, stopped: { error in
          let code = (error as? RoomLocalError)?.rawValue ?? ModelDiagnostics.reason(error)
          SessionJournal.note(.error(stage: "room", code: code), in: directory)
        }) { final, healthy in
          guard stream else { return }
          try await join(final, scanID: scanID, preview: preview, context: context, healthy: healthy)
        }
        if stream {
          await RoomActivity.shared.update(scanID, streaming: false)
        }
      }
    }

    private static func join(_ grant: Grant, scanID: UUID, preview: RoomPreview, context: CIContext,
      healthy: (Duration) -> Void) async throws {
      // Room.init prepares AudioManager. Fail closed on the live side before
      // constructing a room if WebRTC cannot disable both audio paths.
      AudioManager.shared.audioSession.isAutomaticConfigurationEnabled = false
      do { try AudioManager.shared.setEngineAvailability(.none) }
      catch { throw RoomLocalError.audioSetup }
      try Task.checkCancellation()
      let controls = Controls(sensor: String(grant.identity.dropFirst(7)))
      let room = Room(delegate: controls)
      do {
        try await room.connect(
          url: grant.url, token: grant.token,
          connectOptions: ConnectOptions(autoSubscribe: false, enableMicrophone: false))
        try await publish(preview, scanID: scanID, sceneID: grant.sceneId, room: room, controls: controls, alignment: grant.alignment,
          context: context, healthy: healthy)
      } catch {
        await room.disconnect()
        throw error
      }
      await room.disconnect()
    }

    private static func publish(
      _ preview: RoomPreview, scanID: UUID, sceneID: UUID, room: Room, controls: Controls, alignment: simd_float4x4,
      context: CIContext, healthy: (Duration) -> Void
    ) async throws {
      var dial = ObserveDial()
      var lastPosition: SIMD3<Float>?
      var lastDirection: SIMD3<Float>?
      var check = ChangeCheck()
      var stills = 0
      var nextStill = 0.0
      var report: UInt64 = 0
      var changed: UInt64 = 0
      var current: Level?
      var capturer: BufferCapturer?
      var streaming = false
      var connectedSince: ContinuousClock.Instant? = .now
      let local = room.localParticipant
      func send(_ packet: Packet) async throws {
        let options = DataPublishOptions(topic: packet.topic, reliable: packet.kind != .pose)
        try await local.publish(data: packet.encode(), options: options)
      }
      while let frame = await preview.next(.stream(controls.pin ?? current ?? .scan), alignment: alignment) {
        try Task.checkCancellation()
        if room.connectionState == .disconnected { throw URLError(.networkConnectionLost) }
        if room.connectionState != .connected {
          connectedSince = nil
          if streaming {
            streaming = false
            await RoomActivity.shared.update(scanID, streaming: false)
          }
        }
        let t = frame.timestamp
        let ms = frame.timing.ms
        let difference = frame.image.map { check.difference(luma($0.pixels)) } ?? 0
        let transform = frame.transform
        let v = transform.columns.3
        let z = transform.columns.2
        let position = SIMD3<Float>(v.x, v.y, v.z)
        let direction = SIMD3<Float>(z.x, z.y, z.z)
        let moving = simd_distance(lastPosition ?? position, position) > 0.02
          || simd_distance(lastDirection ?? direction, direction) > 0.03
        if moving || lastPosition == nil {
          lastPosition = position
          lastDirection = direction
        }
        let level = dial.step(
          ms: ms, recording: frame.recording, moving: moving,
          difference: difference, pin: controls.pin)
        if difference >= 12 && ms >= changed {
          let data = try JSONEncoder().encode(["difference": difference, "ms": Double(ms)])
          try await local.publish(
            data: data, options: DataPublishOptions(topic: "change", reliable: true))
          changed = ms + 1000
        }
        if current != level {
          current = level
          report = 0
        }
        if let image = frame.image {
          if let capturer {
            capturer.capture(image.pixels)
          } else {
            // Publish once. Keep the dimensions and encoder fixed across pins,
            // Stop and Observe. The delegate changes the input rate.
            let size = Dimensions(width: Int32(CVPixelBufferGetWidth(image.pixels)),
              height: Int32(CVPixelBufferGetHeight(image.pixels)))
            let fps = PreviewAdmission.maxFPS
            let options = BufferCaptureOptions(dimensions: size, fps: fps)
            let track = LocalVideoTrack.createBufferTrack(name: "video", source: .camera, options: options)
            try await track.start()
            guard let buffer = track.capturer as? BufferCapturer else { throw RoomLocalError.noBufferCapturer }
            buffer.capture(image.pixels)
            let encoding = VideoEncoding(maxBitrate: 900_000, maxFps: fps)
            _ = try await local.publish(videoTrack: track,
              options: VideoPublishOptions(encoding: encoding, simulcast: false, preferredCodec: .vp8))
            capturer = buffer
          }
          try await local.publish(
            data: JSONEncoder().encode(frame.timing), options: DataPublishOptions(topic: "frame"))
        }
        if ms >= report {
          let state: [String: Any] = [
            "level": level.rawValue, "pin": controls.pin?.rawValue as Any? ?? NSNull(),
            "simulated": false,
          ]
          try await local.publish(
            data: JSONSerialization.data(withJSONObject: state),
            options: DataPublishOptions(topic: "budget", reliable: true))
          report = ms + 1000
        }
        let pos = transform.columns.3
        let q = simd_quatf(transform).vector
        var pose = Packet(.pose, ms: ms)
        pose.values = [pos.x, pos.y, pos.z, q.x, q.y, q.z, q.w]
        try await send(pose)
        if let packet = frame.depth {
          try await send(packet)
          if level == .scan, stills < 2, t >= nextStill, let image = frame.image {
            stills += 1
            nextStill = t + 0.4
            if let data = still(image.pixels, timing: frame.timing, context: context, transform: transform) {
              try await local.publish(
                data: data, options: DataPublishOptions(topic: "still", reliable: true))
            }
          }
        }
        for packet in frame.mesh { try await send(packet) }
        if room.connectionState == .connected {
          if !streaming, capturer != nil {
            streaming = true
            await RoomActivity.shared.update(scanID, streaming: true, scene: sceneID)
          }
          let now = ContinuousClock.now
          healthy((connectedSince ?? now).duration(to: now))
          connectedSince = connectedSince ?? now
        } else { connectedSince = nil }
      }
    }

    private static func still(
      _ pixels: CVPixelBuffer, timing: PreviewTiming, context: CIContext, transform: simd_float4x4
    ) -> Data? {
      let source = CIImage(cvPixelBuffer: pixels)
      let scale: CGFloat = 320 / source.extent.width
      let image = source.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
      let quality = CIImageRepresentationOption(
        rawValue: kCGImageDestinationLossyCompressionQuality as String)
      let p = transform.columns.3
      let q = simd_quatf(transform).vector
      let pose: [Float] = [p.x, p.y, p.z, q.x, q.y, q.z, q.w]
      guard let space = CGColorSpace(name: CGColorSpace.sRGB),
        let jpeg = context.jpegRepresentation(of: image, colorSpace: space, options: [quality: 0.55]),
        let data = try? JSONEncoder().encode(ScanStill(timing: timing, pose: pose, jpeg: jpeg)),
        data.count < 15 * 1024
      else { return nil }
      return data
    }

    private static func luma(_ image: CVPixelBuffer) -> [UInt8] {
      guard CVPixelBufferGetPlaneCount(image) > 0,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
      else { return [] }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard let base = CVPixelBufferGetBaseAddressOfPlane(image, 0) else { return [] }
      let w = CVPixelBufferGetWidthOfPlane(image, 0)
      let h = CVPixelBufferGetHeightOfPlane(image, 0)
      let stride = CVPixelBufferGetBytesPerRowOfPlane(image, 0)
      return (0..<576).map { i in
        let row = (i / 32) * h / 18
        return base.load(fromByteOffset: row * stride + (i % 32) * w / 32, as: UInt8.self)
      }
    }
  }
#endif
