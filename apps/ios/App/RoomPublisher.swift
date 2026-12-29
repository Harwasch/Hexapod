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

  // Delegate callbacks can arrive on any thread. Replay only a complete pair from this connection.
  private final class Controls: NSObject, RoomDelegate, @unchecked Sendable {
    struct Pin: Decodable {
      let sensorId: String
      let level: Level?
    }
    struct Ping: Decodable { let sent: UInt64 }
    let sensor: String
    private let lock = NSLock()
    private var requested: Level?
    private var latest: SurfacePair?
    private var schedule: SurfaceSchedule
    let uplink: ScanUplink
    private var meshFailure: Error?
    var meshHz: Int {
      guard !uplink.sendingReliable, lock.withLock({ meshFailure == nil }) else { return 0 }
      return uplink.plan.shapeHz
    }

    func checkMesh() throws {
      if let error = lock.withLock({ meshFailure }) { throw error }
    }

    func finishMesh(_ start: ContinuousClock.Instant, failure: Error? = nil) {
      if let failure { lock.withLock { meshFailure = failure } }
      uplink.endReliable(start)
    }

    func reliable(_ data: Data, room: Room, options: DataPublishOptions) async throws {
      let start = uplink.beginReliable()
      defer { uplink.endReliable(start) }
      try await room.localParticipant.publish(data: data, options: options)
    }

    var progress: SurfaceSchedule { lock.withLock { schedule } }

    func connected(_ room: Room) {
      lock.withLock { schedule.connected(room: room.sid?.stringValue, sensor: sensor) }
    }
    func topic() -> String? {
      lock.withLock { schedule.topic(at: ProcessInfo.processInfo.systemUptime, pending: false, hz: uplink.plan.pairsHz) }
    }
    func sending(_ ms: UInt64) { lock.withLock { schedule.sending(ms) } }

    func remember(_ pair: SurfacePair?) { lock.withLock { latest = pair } }
    func room(_ room: Room, participantDidConnect participant: RemoteParticipant) {
      guard !uplink.plan.stopped, let viewer = participant.identity, viewer.stringValue.hasPrefix("viewer:"),
        let pair = lock.withLock({ latest }) else { return }
      Task {
        for (topic, bytes) in pair.replay {
          let options = DataPublishOptions(destinationIdentities: [viewer], topic: topic, reliable: true)
          try? await self.reliable(bytes, room: room, options: options)
        }
      }
    }
    var pin: Level? { lock.withLock { requested } }
    init(sensor: String, uplink: ScanUplink, schedule: SurfaceSchedule = SurfaceSchedule()) {
      self.uplink = uplink
      self.sensor = sensor
      self.schedule = schedule
    }
    func room(
      _ room: Room, participant: RemoteParticipant?, didReceiveData data: Data,
      forTopic topic: String, encryptionType: EncryptionType
    ) {
      guard let identity = participant?.identity else { return }
      if topic == "pressure", identity.stringValue.hasPrefix("worker:") {
        uplink.pressure(data)
      }
      if topic == "still.ack.v1", identity.stringValue.hasPrefix("worker:"),
        let ms = UInt64(String(decoding: data, as: UTF8.self)) {
        lock.withLock { schedule.acknowledge(ms) }
      }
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
    private static func sample(_ frame: RoomFrame, context: CIContext) -> (frame: PlaceFrame, jpeg: Data)? {
      let quality = CIImageRepresentationOption(
        rawValue: kCGImageDestinationLossyCompressionQuality as String)
      guard let packet = frame.depth, let image = frame.image,
        let space = CGColorSpace(name: CGColorSpace.sRGB),
        let jpeg = context.jpegRepresentation(of: CIImage(cvPixelBuffer: image.pixels),
          colorSpace: space, options: [quality: 0.88]) else { return nil }
      let p = frame.transform.columns.3
      let q = simd_quatf(frame.transform).vector
      guard let view = PlaceFrame(pose: [p.x, p.y, p.z, q.x, q.y, q.z, q.w], timing: frame.timing,
        depth: packet, jpeg: jpeg) else { return nil }
      return (view, jpeg)
    }

    /// The place is picked before Scan: `target` names it, or `target == nil` is a new
    /// place (admission carries choice "new", so the server never guesses or asks).
    @MainActor static func start(
      scanID: UUID, uplink: ScanUplink, ingress: ScanIngress, directory: URL, target: UUID?,
      session: @escaping @MainActor @Sendable () -> ScanSession?,
      location: @escaping @MainActor @Sendable () -> PlaceLocation?
    ) -> Task<Void, Never>? {
      let config = ServiceConfiguration(defaults: .standard)
      guard let root = config.sceneRoot else { return nil }
      let preview = RoomPreview(uplink: uplink)
      let stream = ScanPreferences.enabled(ScanPreferences.stream)
      RoomActivity.shared.begin(scanID)
      ingress.attachPreview(preview)
      return Task.detached(priority: .utility) {
        defer { preview.finish() }
        var request = SceneHTTP.admission(root: root, target: target, token: config.writeToken)
        let context = CIContext(options: [.cacheIntermediates: false])
        var burst = PlaceRequest(location: await location())
        if target == nil { burst.choice = "new" }
        var opening: SurfacePair?
        let began: Double
        do {
          guard let first = await preview.next(.place(after: 0)) else { return }
          began = first.timestamp
          if stream { opening = surface(first, context: context) }
          if let view = sample(first, context: context) { burst.keyframes.append(view.frame) }
        }
        var collected = false
        let surfaces = SurfaceProgress()
        await RoomStartRetry.run(retry: SceneHTTP.roomRetry, sleep: { delay in
          opening = nil
          if stream { await RoomActivity.shared.update(scanID, streaming: false) }
          try await Task.sleep(for: delay)
        }, resolve: {
          if request.httpBody == nil {
            // Read late: a loaded map the session gave up on must not be reported as its start.
            burst.session = await session()
            request.httpBody = try burst.start(scanID, placeID: target)
          }
          // Re-admission with the same UUID recovers a committed grant after
          // a lost reply, even if the failure occurred after publication.
          var final = try JSONDecoder().decode(RoomGrant.self,
            from: try await SceneHTTP.grant(request, expected: 201))
          // A stale server must never publish a targeted scan to a different room.
          let nextStep = try PlaceAdmission.afterAdmission(final, target: target, acceptsRoom: config.acceptsRoom)
          if nextStep != .publish {
            opening = nil
            var holding: Task<Void, Never>?
            if stream && nextStep == .preview {
              let grant = final
              let frames = preview.startHolding()
              holding = Task { await hold(grant, frames: frames, uplink: uplink) }
            }
            defer {
              preview.stopHolding()
              holding?.cancel()
            }
            if !collected {
              var next = began + Double(burst.keyframes.count) * 1.3
              while burst.keyframes.count < 3, let frame = await preview.next(.place(after: next)) {
                guard frame.recording else { break }
                if let view = sample(frame, context: context) {
                  burst.keyframes.append(view.frame)
                  next = frame.timestamp + 1.3
                } else { next = frame.timestamp + 0.2 }
                if frame.timestamp >= began + 2.6 { break }
              }
              burst.location = await location() ?? burst.location
              collected = true
            }
            // The choice is already made; a suggestion is never put to the person.
            final = try await PlaceAdmission.match(request, scanID: scanID, evidence: &burst) { _ in false }
          }
          try Task.checkCancellation()
          final = try PlaceAdmission.publishable(final, target: target, acceptsRoom: config.acceptsRoom)
          try? ScanVisit(sceneID: final.sceneId).save(directory)
          return final
        }, stopped: { error in
          let code = (error as? RoomLocalError)?.rawValue ?? ModelDiagnostics.reason(error)
          SessionJournal.note(.error(stage: "room", code: code), in: directory)
        }) { final, healthy in
          guard stream else { return }
          try await join(final, scanID: scanID, uplink: uplink, preview: preview, opening: opening, surfaces: surfaces,
            context: context, healthy: healthy)
        }
        if stream {
          await RoomActivity.shared.update(scanID, streaming: false)
        }
      }
    }

    // Preview credentials are data-only. No video, mesh, pose, frame notices
    // or worker stills can escape registration through this connection.
    private static func hold(_ grant: RoomGrant, frames: AsyncStream<RoomFrame>, uplink: ScanUplink) async {
      guard (try? prepareRoom()) != nil else { return }
      let controls = Controls(sensor: String(grant.identity.dropFirst("preview:".count)), uplink: uplink)
      let room = Room(delegate: controls)
      do {
        try await room.connect(url: grant.url, token: grant.token,
          connectOptions: ConnectOptions(autoSubscribe: false, enableMicrophone: false))
        let context = CIContext(options: [.cacheIntermediates: false])
        for await frame in frames {
          try Task.checkCancellation()
          guard room.connectionState == .connected else {
            controls.remember(nil)
            continue
          }
          if let pair = surface(frame, context: context) {
            try await sendPair(pair, topic: SurfacePair.topic, room: room, controls: controls)
          }
        }
      } catch {
        // Registration proceeds independently, even when LiveKit is unavailable.
      }
      await room.disconnect()
    }

    private static func sendPair(_ pair: SurfacePair, topic: String, room: Room, controls: Controls) async throws {
      if topic == "still" { controls.sending(pair.ms) }
      try await controls.reliable(pair.depth, room: room,
        options: DataPublishOptions(topic: "depth", reliable: true))
      try await controls.reliable(pair.still, room: room,
        options: DataPublishOptions(topic: topic, reliable: true))
      controls.remember(pair)
    }

    /// The surface schedule's progress survives reconnects. A reference, not an
    /// inout across awaits: the optimizer crashed splitting that coroutine.
    final class SurfaceProgress: @unchecked Sendable {
      var value = SurfaceSchedule()
    }

    private static func prepareRoom() throws {
      // Room.init prepares AudioManager. Fail closed on the live side before
      // constructing a room if WebRTC cannot disable both audio paths.
      AudioManager.shared.audioSession.isAutomaticConfigurationEnabled = false
      do { try AudioManager.shared.setEngineAvailability(.none) }
      catch { throw RoomLocalError.audioSetup }
      try Task.checkCancellation()
    }

    private static func join(_ grant: RoomGrant, scanID: UUID, uplink: ScanUplink, preview: RoomPreview,
      opening: SurfacePair?, surfaces: SurfaceProgress, context: CIContext,
      healthy: (Duration) -> Void) async throws {
      try prepareRoom()
      let controls = Controls(sensor: String(grant.identity.dropFirst(7)), uplink: uplink, schedule: surfaces.value)
      let room = Room(delegate: controls)
      do {
        try await room.connect(
          url: grant.url, token: grant.token,
          connectOptions: ConnectOptions(autoSubscribe: false, enableMicrophone: false))
        controls.connected(room)
        try await publish(preview, scanID: scanID, sceneID: grant.sceneId, room: room, controls: controls, alignment: grant.alignment,
          geometry: grant.publishesGeometry, opening: grant.canReuseOpening ? opening : nil, context: context, healthy: healthy)
      } catch {
        surfaces.value = controls.progress
        await room.disconnect()
        throw error
      }
      surfaces.value = controls.progress
      await room.disconnect()
    }

    private static func publish(
      _ preview: RoomPreview, scanID: UUID, sceneID: UUID, room: Room, controls: Controls, alignment: simd_float4x4,
      geometry: Bool, opening: SurfacePair?, context: CIContext, healthy: (Duration) -> Void
    ) async throws {
      var dial = ObserveDial()
      var lastPosition: SIMD3<Float>?
      var lastDirection: SIMD3<Float>?
      var check = ChangeCheck()
      var report: UInt64 = 0
      var changed: UInt64 = 0
      var current: Level?
      var capturer: BufferCapturer?
      var published: LocalTrackPublication?
      var videoTrack: LocalVideoTrack?
      var bitrate = 0
      var sampleAt = ContinuousClock.now
      var lastUpgrade = sampleAt
      var rotation: Int?
      var streaming = false
      var connectedSince: ContinuousClock.Instant? = .now
      let local = room.localParticipant
      var meshTask: Task<Void, Never>?
      defer { meshTask?.cancel() }
      // A founding scan need not even wait for the next AR frame or mesh copy.
      if let opening, let topic = controls.topic() {
        try await sendPair(opening, topic: topic, room: room, controls: controls)
      }
      var previousDemand: Level?
      while true {
        let demand: Level = room.connectionState == .connected ? (controls.pin ?? current ?? .scan) : .idle
        let delay = demand.previewDelay(after: previousDemand)
        if delay > 0 { try await Task.sleep(for: .seconds(delay)) }
        previousDemand = demand
        guard let frame = await preview.next(.stream(demand), alignment: alignment,
          meshHz: { controls.meshHz }) else { break }
        try Task.checkCancellation()
        try controls.checkMesh()
        if room.connectionState == .disconnected { throw URLError(.networkConnectionLost) }
        if room.connectionState != .connected {
          connectedSince = nil
          controls.remember(nil)
          if streaming {
            streaming = false
            await RoomActivity.shared.update(scanID, streaming: false)
          }
          continue
        }
        if connectedSince == nil { controls.connected(room) }
        // The publishing ICE pair measures this phone's round trip to the
        // room, without assuming synchronized viewer or worker clocks.
        let instant = ContinuousClock.now
        if instant >= sampleAt {
          sampleAt = instant + .seconds(1)
          if let stats = videoTrack?.statistics,
            let id = stats.transportStats?.selectedCandidatePairId,
            let rtt = stats.iceCandidatePair.first(where: { $0.id == id })?.currentRoundTripTime {
            controls.uplink.budget.withLock { $0.roomRTT(seconds: rtt) }
          }
        }
        let limits = controls.uplink.plan
        if limits.stopped {
          controls.remember(nil)
          if streaming {
            streaming = false
            await RoomActivity.shared.update(scanID, streaming: false)
          }
          continue
        }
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
        if geometry {
          let pos = transform.columns.3
          let q = simd_quatf(transform).vector
          var pose = Packet(.pose, ms: ms)
          pose.values = [pos.x, pos.y, pos.z, q.x, q.y, q.z, q.w]
          try await local.publish(data: pose.encode(), options: DataPublishOptions(topic: pose.topic))
          if let mesh = frame.mesh {
            let publish: @Sendable () async throws -> Void = {
              if mesh.coarse {
                var bytes = Data()
                for packet in mesh.packets {
                  let coarse = packet.coarseMesh()
                  if !coarse.indices.isEmpty { bytes.append(try coarse.encode()) }
                }
                if !bytes.isEmpty && bytes.count < 15 * 1024 {
                  try await local.publish(data: bytes,
                    options: DataPublishOptions(topic: "mesh.preview.v1", reliable: true))
                }
              } else if let packet = mesh.packets.first {
                try await local.publish(data: packet.encode(),
                  options: DataPublishOptions(topic: packet.topic, reliable: true))
              }
            }
            // Reserve the reliable slot before asking for the next pose.
            let start = controls.uplink.beginReliable()
            meshTask = Task {
              do {
                try await publish()
                controls.finishMesh(start)
              } catch { controls.finishMesh(start, failure: error) }
            }
          }
        }
        if difference >= 12 && ms >= changed {
          let data = try JSONEncoder().encode(["difference": difference, "ms": Double(ms)])
          try await controls.reliable(data, room: room,
            options: DataPublishOptions(topic: "change", reliable: true))
          changed = ms + 1000
        }
        if current != level {
          current = level
          report = 0
        }
        if geometry, level == .scan, !frame.fine.isEmpty {
          let at = transform.columns.3
          let q = simd_quatf(transform).vector
          let pose = [at.x, at.y, at.z, q.x, q.y, q.z, q.w]
          for grid in frame.fine {
            guard let data = grid.encode(ms: ms, pose: pose, k: frame.timing.k, deflate: deflated) else { continue }
            try await controls.reliable(data, room: room,
              options: DataPublishOptions(topic: FineDepth.topic, reliable: true))
            break
          }
        }
        // One exposure, one depth send. Do this before awaiting track publication.
        if geometry, let packet = frame.depth {
          if level == .scan, frame.image != nil,
            let topic = controls.topic(),
            let pair = surface(frame, context: context) {
            try await sendPair(pair, topic: topic, room: room, controls: controls)
          } else if limits.depth {
            try await controls.reliable(packet.encode(), room: room,
              options: DataPublishOptions(topic: packet.topic, reliable: true))
          }
        }
        if let image = frame.image {
          // Viewers show this rotation. LiveKit applies it to the pixels the worker
          // receives, so the frame notice says how to turn them back to sensor space.
          let degrees = PreviewRotation.degrees(upX: transform.columns.0.y, upY: transform.columns.1.y,
            previous: rotation)
          rotation = degrees
          let orientation = VideoRotation(rawValue: degrees) ?? ._90
          // LiveKit binds the encoder budget at publication. Drop quality
          // immediately, but wait for sustained headroom before republishing.
          if let publication = published, limits.videoBitrate < bitrate
            || (limits.videoBitrate > bitrate && instant - lastUpgrade >= .seconds(4)) {
            try await local.unpublish(publication: publication)
            published = nil
            videoTrack = nil
            capturer = nil
          }
          if let capturer {
            capturer.capture(image.pixels, rotation: orientation)
          } else {
            let size = Dimensions(width: Int32(CVPixelBufferGetWidth(image.pixels)),
              height: Int32(CVPixelBufferGetHeight(image.pixels)))
            let fps = PreviewAdmission.maxFPS
            let options = BufferCaptureOptions(dimensions: size, fps: fps)
            let track = LocalVideoTrack.createBufferTrack(name: "video", source: .camera, options: options, reportStatistics: true)
            try await track.start()
            guard let buffer = track.capturer as? BufferCapturer else { throw RoomLocalError.noBufferCapturer }
            buffer.capture(image.pixels, rotation: orientation)
            bitrate = limits.videoBitrate
            lastUpgrade = instant
            let encoding = VideoEncoding(maxBitrate: bitrate, maxFps: fps)
            published = try await local.publish(videoTrack: track,
              options: VideoPublishOptions(encoding: encoding, simulcast: false, preferredCodec: .vp8))
            videoTrack = track
            capturer = buffer
          }
          try await local.publish(
            data: JSONEncoder().encode(
              FrameNotice(timing: frame.timing, rotation: degrees, print: lumaPrint(image.pixels))),
            options: DataPublishOptions(topic: "frame"))
        }
        if ms >= report {
          let state: [String: Any] = [
            "level": level.rawValue, "pin": controls.pin?.rawValue as Any? ?? NSNull(),
            "simulated": false,
          ]
          try await controls.reliable(JSONSerialization.data(withJSONObject: state), room: room,
            options: DataPublishOptions(topic: "budget", reliable: true))
          report = ms + 1000
        }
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

    private static func surface(_ frame: RoomFrame, context: CIContext) -> SurfacePair? {
      guard let image = frame.image, let depth = frame.depth,
        let space = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
      let source = CIImage(cvPixelBuffer: image.pixels)
      let quality = CIImageRepresentationOption(
        rawValue: kCGImageDestinationLossyCompressionQuality as String)
      let p = frame.transform.columns.3
      let q = simd_quatf(frame.transform).vector
      return SurfacePair(depth: depth, timing: frame.timing, pose: [p.x, p.y, p.z, q.x, q.y, q.z, q.w]) { width in
        let scale = CGFloat(width) / source.extent.width
        let small = source.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        return context.jpegRepresentation(of: small, colorSpace: space, options: [quality: 0.55])
      }
    }

    // Sensor-space pixels exactly as handed to the encoder, so the worker can pair video with this notice.
    private static func lumaPrint(_ image: CVPixelBuffer) -> [UInt8]? {
      guard CVPixelBufferGetPlaneCount(image) > 0,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
      else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard let base = CVPixelBufferGetBaseAddressOfPlane(image, 0) else { return nil }
      let print = LumaPrint.make(base, width: CVPixelBufferGetWidthOfPlane(image, 0),
        height: CVPixelBufferGetHeightOfPlane(image, 0), stride: CVPixelBufferGetBytesPerRowOfPlane(image, 0))
      return print.isEmpty ? nil : print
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
  extension RoomGrant {
    var alignment: simd_float4x4 {
      guard let p = pose, p.count == 7, p.allSatisfy(\.isFinite) else { return matrix_identity_float4x4 }
      var m = simd_float4x4(simd_quatf(ix: p[3], iy: p[4], iz: p[5], r: p[6]).normalized)
      m.columns.3 = SIMD4(p[0], p[1], p[2], 1)
      return m
    }
  }
#endif
