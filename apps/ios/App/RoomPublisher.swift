#if canImport(LiveKit) && canImport(ARKit) && os(iOS)
  @preconcurrency import ARKit
  import CoreImage
  import Foundation
  import ImageIO
  import LiveKit
  import LiveLink
  import Observation
  import simd

  private func nowMS() -> UInt64 { UInt64(Date().timeIntervalSince1970 * 1000) }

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

  @MainActor @Observable final class PlacePrompt {
    static let shared = PlacePrompt()
    private(set) var thumbnail: Data?
    private var response: AsyncStream<Bool>.Continuation?

    func choose(_ existing: Bool) {
      response?.yield(existing)
      response?.finish()
      response = nil
      thumbnail = nil
    }

    func ask(_ data: Data) async -> Bool {
      choose(false)
      let (stream, reply) = AsyncStream<Bool>.makeStream()
      response = reply
      thumbnail = data
      for await answer in stream { return answer }
      if thumbnail == data { choose(false) }
      return false
    }
  }

  // One consumer per scan. Dropping a preview never backpressures the archive writer.
  enum RoomPublisher {
    private struct Suggestion: Decodable { let sceneId: UUID, thumbnail: Data }
    private struct Grant: Decodable {
      let url, token, identity: String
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

    private static func sample(_ frame: ARFrame, context: CIContext) -> PlaceFrame? {
      let ms = nowMS()
      let k = frame.camera.intrinsics
      let size = frame.camera.imageResolution
      let timing = PreviewTiming(
        ms: ms, fx: k.columns.0.x, fy: k.columns.1.y, cx: k.columns.2.x, cy: k.columns.2.y,
        width: Float(size.width), height: Float(size.height))
      let source = CIImage(cvPixelBuffer: frame.capturedImage)
      let scale: CGFloat = 640 / source.extent.width
      let quality = CIImageRepresentationOption(
        rawValue: kCGImageDestinationLossyCompressionQuality as String)
      guard case .normal = frame.camera.trackingState,
        let map = frame.sceneDepth?.depthMap, let packet = depth(map, ms: ms),
        let space = CGColorSpace(name: CGColorSpace.sRGB),
        let jpeg = context.jpegRepresentation(
          of: source.transformed(by: CGAffineTransform(scaleX: scale, y: scale)),
          colorSpace: space, options: [quality: 0.88])
      else { return nil }
      let p = frame.camera.transform.columns.3
      let q = simd_quatf(frame.camera.transform).vector
      return PlaceFrame(pose: [p.x, p.y, p.z, q.x, q.y, q.z, q.w], timing: timing,
                        depth: packet, jpeg: jpeg)
    }

    private static func match(
      _ initial: URLRequest, scanID: UUID, burst: PlaceRequest
    ) async throws -> Grant {
      var request = initial
      request.url = initial.url?.appendingPathComponent(scanID.uuidString + "/match")
      var evidence = burst
      for _ in 0..<2 {
        request.httpBody = try JSONEncoder().encode(evidence)
        let (body, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
          throw URLError(.badServerResponse)
        }
        let grant = try JSONDecoder().decode(Grant.self, from: body)
        guard let choice = grant.suggestion else { return grant }
        try Task.checkCancellation()
        let join = await PlacePrompt.shared.ask(choice.thumbnail)
        evidence.choice = join ? choice.sceneId.uuidString : "new"
      }
      throw URLError(.cannotParseResponse)
    }

    @MainActor static func start(
      scanID: UUID, ingress: ScanIngress,
      location: @escaping @MainActor @Sendable () -> PlaceLocation?
    ) -> Task<Void, Never>? {
      let config = ServiceConfiguration(defaults: .standard)
      guard let root = config.sceneRoot else { return nil }
      let token = config.writeToken
      let (stream, continuation) = AsyncStream<ScanFrame>.makeStream(
        bufferingPolicy: .bufferingNewest(1))
      ingress.attachPreview(continuation)
      return Task.detached(priority: .utility) {
        defer { continuation.finish() }
        var request = URLRequest(url: root.appendingPathComponent("phone"))
        request.httpMethod = "POST"
        request.timeoutInterval = 10
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if !token.isEmpty {
          request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        }
        let context = CIContext()
        var burst = PlaceRequest(location: await location())
        var began = 0.0
        for await first in stream {
          began = first.frame.timestamp
          if let view = sample(first.frame, context: context) { burst.keyframes.append(view) }
          break
        }
        request.httpBody = try? burst.start(scanID)
        var retry = RoomStartRetry()
        while !Task.isCancelled {
          var status: Int?
          if let (body, response) = try? await URLSession.shared.data(for: request) {
            status = (response as? HTTPURLResponse)?.statusCode
            if status == 201 {
              // A truncated response may follow a successful server commit.
              status = nil
              if let grant = try? JSONDecoder().decode(Grant.self, from: body),
                config.acceptsRoom(grant.url), !Task.isCancelled
              {
                var final = grant
                if grant.result == "pending" {
                  // Only JPEG and axial depth survive each iteration. Never retain ARFrames
                  // while waiting for the network or the one-tap decision.
                  var next = began + 1.3
                  for await item in stream {
                    let t = item.frame.timestamp
                    if !item.recording || burst.keyframes.count >= 3 { break }
                    if t >= next, let view = sample(item.frame, context: context) {
                      burst.keyframes.append(view)
                      next = t + 1.3
                    }
                    if t >= began + 2.6 { break }
                  }
                  burst.location = await location() ?? burst.location
                  if let resolved = try? await match(request, scanID: scanID, burst: burst) {
                    final = resolved
                  }
                }
                if final.result != "pending", config.acceptsRoom(final.url), !Task.isCancelled,
                  await join(final, stream: stream) { return }
              }
            }
          }
          guard !Task.isCancelled, let delay = retry.next(status: status) else { return }
          do {
            try await Task.sleep(for: delay)
          } catch { return }
        }
      }
    }

    // Only failures before joining are safe to retry with a fresh grant.
    private static func join(_ grant: Grant, stream: AsyncStream<ScanFrame>) async -> Bool {
      let controls = Controls(sensor: String(grant.identity.dropFirst(7)))
      let room = Room(delegate: controls)
      do {
        try await room.connect(
          url: grant.url, token: grant.token,
          connectOptions: ConnectOptions(autoSubscribe: false))
      } catch {
        await room.disconnect()
        return false
      }
      try? await publish(stream, room: room, controls: controls, alignment: grant.alignment)
      await room.disconnect()
      return true
    }

    private static func publish(
      _ stream: AsyncStream<ScanFrame>, room: Room, controls: Controls, alignment: simd_float4x4
    )
      async throws
    {
      var dial = ObserveDial()
      var lastPosition: SIMD3<Float>?
      var lastDirection: SIMD3<Float>?
      var check = ChangeCheck()
      var mesh = AnchorPreview()
      var lastPose = 0.0
      var lastVideo = 0.0
      var lastDepth = 0.0
      var lastMesh = 0.0
      let context = CIContext()
      var stills = 0
      var nextStill = 0.0
      var report: UInt64 = 0
      var changed: UInt64 = 0
      var current: Level?
      var publication: LocalTrackPublication?
      var capturer: BufferCapturer?
      let local = room.localParticipant
      func send(_ packet: Packet) async throws {
        let options = DataPublishOptions(topic: packet.topic, reliable: packet.kind != .pose)
        try await local.publish(data: packet.encode(), options: options)
      }
      for await sample in stream {
        try Task.checkCancellation()
        let frame = sample.frame
        let t = frame.timestamp
        let ms = nowMS()
        let difference = check.difference(luma(frame.capturedImage))
        let transform = alignment * frame.camera.transform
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
          ms: ms, recording: sample.recording, moving: moving,
          difference: difference, pin: controls.pin)
        let p = level.preset
        if difference >= 12 && ms >= changed {
          let data = try JSONEncoder().encode(["difference": difference, "ms": Double(ms)])
          try await local.publish(
            data: data, options: DataPublishOptions(topic: "change", reliable: true))
          changed = ms + 1000
        }
        if current != level {
          if let publication { try await local.unpublish(publication: publication) }
          let size = Dimensions(width: Int32(p.height * 16 / 9), height: Int32(p.height))
          let options = BufferCaptureOptions(dimensions: size, fps: p.fps)
          let track = LocalVideoTrack.createBufferTrack(
            name: "video", source: .camera, options: options)
          try await track.start()
          guard let buffer = track.capturer as? BufferCapturer else { return }
          capturer = buffer
          buffer.capture(frame.capturedImage)
          lastVideo = t
          let encoding = VideoEncoding(maxBitrate: (p.kbps - 80 * p.depth) * 1000, maxFps: p.fps)
          publication = try await local.publish(
            videoTrack: track,
            options: VideoPublishOptions(encoding: encoding, simulcast: false))
          current = level
          report = 0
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
        if t - lastPose >= 1 / Double(p.poses) - 0.001 {
          lastPose = t
          let pos = transform.columns.3
          let q = simd_quatf(transform).vector
          var pose = Packet(.pose, ms: ms)
          pose.values = [pos.x, pos.y, pos.z, q.x, q.y, q.z, q.w]
          try await send(pose)
        }
        let k: simd_float3x3 = frame.camera.intrinsics
        let size: CGSize = frame.camera.imageResolution
        let timing = PreviewTiming(
          ms: ms, fx: k.columns.0.x, fy: k.columns.1.y, cx: k.columns.2.x, cy: k.columns.2.y,
          width: Float(size.width), height: Float(size.height))
        if t - lastVideo >= 1 / Double(p.fps) - 0.001 {
          lastVideo = t
          capturer?.capture(frame.capturedImage)
          try await local.publish(
            data: JSONEncoder().encode(timing), options: DataPublishOptions(topic: "frame"))
        }
        if p.depth > 0, t - lastDepth >= 1 / Double(p.depth) - 0.001,
          let map = frame.sceneDepth?.depthMap
        {
          lastDepth = t
          if let packet = depth(map, ms: ms) {
            try await send(packet)
            if level == .scan, stills < 2, t >= nextStill {
              stills += 1
              nextStill = t + 0.4
              if let data = still(frame, timing: timing, context: context, transform: transform) {
                try await local.publish(
                  data: data, options: DataPublishOptions(topic: "still", reliable: true))
              }
            }
          }
        }
        if p.mesh && t - lastMesh >= 0.1 {
          lastMesh = t
          for packet in mesh.next(frame, alignment: alignment) { try await send(packet) }
        }
      }
    }

    private static func still(
      _ frame: ARFrame, timing: PreviewTiming, context: CIContext, transform: simd_float4x4
    ) -> Data? {
      let source = CIImage(cvPixelBuffer: frame.capturedImage)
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
    private static func depth(_ image: CVPixelBuffer, ms: UInt64) -> Packet? {
      guard CVPixelBufferGetPixelFormatType(image) == kCVPixelFormatType_DepthFloat32,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
      else { return nil }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      guard let base = CVPixelBufferGetBaseAddress(image) else { return nil }
      let w = CVPixelBufferGetWidth(image)
      let h = CVPixelBufferGetHeight(image)
      let stride = CVPixelBufferGetBytesPerRow(image)
      var result = Packet(.depth, ms: ms)
      result.width = 80
      result.height = 60
      for y in 0..<60 {
        let row = ((2 * y + 1) * h / 120) * stride
        for x in 0..<80 {
          let z = base.load(fromByteOffset: row + ((2 * x + 1) * w / 160) * 4, as: Float.self)
          result.indices.append(z > 0 && z < 65.535 ? UInt16(z * 1000) : 0)
        }
      }
      return result
    }
  }

  // Refresh one bounded section each tick, including unchanged geometry for late subscribers.
  private struct AnchorPreview {
    private var schedule = MeshSchedule()
    mutating func next(_ frame: ARFrame, alignment: simd_float4x4) -> [Packet] {
      let anchors = frame.anchors.compactMap { $0 as? ARMeshAnchor }
      let counts = Dictionary(
        anchors.map { ($0.identifier, $0.geometry.faces.count) },
        uniquingKeysWith: { _, last in last })
      let (removed, batch) = schedule.next(counts)
      var packets = removed.map { key in
        var packet = Packet(.remove, ms: nowMS())
        packet.anchor = key
        return packet
      }
      guard let batch, let anchor = anchors.first(where: { $0.identifier == batch.anchor }) else {
        return packets
      }
      let range = batch.faces
      let vertices = anchor.geometry.vertices
      let faces = anchor.geometry.faces
      guard vertices.format == .float3, faces.indexCountPerPrimitive == 3,
        [2, 4].contains(faces.bytesPerIndex)
      else { return packets }
      var packet = Packet(batch.kind, ms: nowMS())
      packet.anchor = batch.id
      packet.color = 0  // Uncoloured spatial geometry.
      var local = [Int: UInt16]()
      let indices = faces.buffer.contents()
      for i in (range.lowerBound * 3)..<(range.upperBound * 3) {
        let index =
          faces.bytesPerIndex == 4
          ? Int(indices.load(fromByteOffset: i * 4, as: UInt32.self))
          : Int(indices.load(fromByteOffset: i * 2, as: UInt16.self))
        guard index < vertices.count else { return packets }
        if let existing = local[index] {
          packet.indices.append(existing)
          continue
        }
        let point = vertices.buffer.contents().advanced(
          by: vertices.offset + index * vertices.stride)
        let f = point.assumingMemoryBound(to: Float.self)
        let v = alignment * anchor.transform * SIMD4<Float>(f[0], f[1], f[2], 1)
        let next = UInt16(packet.values.count / 3)
        local[index] = next
        packet.indices.append(next)
        packet.values += [v.x, v.y, v.z]
      }
      packets.append(packet)
      return packets
    }
  }
#endif
