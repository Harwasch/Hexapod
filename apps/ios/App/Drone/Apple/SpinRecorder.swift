#if os(iOS) && canImport(ARKit)
  import ARKit
  import Capture
  import CoreImage
  import DroneKit
  import DroneMission
  import DroneTrack
  import LiveSplat

  /// Feed accepted phone frames in sensor orientation while the normal recorder publishes
  /// the scan. The ARSession must continue in that world until placement.
  @MainActor final class DroneSpinRecorder {
    private let context = CIContext()
    private let error: Double
    private var capture: SpinCapture?
    private var lastTime = -Double.infinity
    private var sectors = Set<Int>()
    /// The camera screen's own session. It can be replaced until the spin starts.
    private let session: @MainActor () -> ARSession?
    init(relativeDepthError: Double, session: @escaping @MainActor () -> ARSession?) {
      self.session = session
      self.error = relativeDepthError
    }

    func phoneImage() -> CGImage? {
      guard let frame = session()?.currentFrame else { return nil }
      // The camera runs in 4K. The screen redraws this 20 times a second.
      let whole = CIImage(cvPixelBuffer: frame.capturedImage)
      let scale = min(1, 1280 / whole.extent.width)
      let image = whole.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
      return context.createCGImage(image, from: image.extent)
    }

    /// Where the phone is, in the same coordinates as the room.
    func spot() -> PlanPoint? {
      guard let camera = session()?.currentFrame?.camera, case .normal = camera.trackingState else {
        return nil
      }
      let p = camera.transform.columns.3
      return PlanPoint(Double(p.x), Double(p.z))
    }

    func start() {
      capture = nil
      lastTime = -.infinity
      sectors.removeAll()
    }

    /// One pass around the phone. Each sector can contribute at most one keyframe.
    func observe() -> Double {
      guard let frame = session()?.currentFrame, frame.timestamp - lastTime >= 0.1,
        case .normal = frame.camera.trackingState
      else { return Double(sectors.count) / 24 }
      let axis = frame.camera.transform.columns.2
      guard axis.x.isFinite, axis.z.isFinite else { return Double(sectors.count) / 24 }
      let angle = atan2(Double(axis.x), Double(axis.z))
      let sector = Int(floor(12 * angle / Double.pi)) + 12
      let index = sector % 24
      if !sectors.contains(index) {
        do {
          if capture == nil { capture = SpinCapture(origin: frame.timestamp) }
          guard var next = capture else { return 0 }
          try append(frame, to: &next)
          capture = next
          lastTime = frame.timestamp
          sectors.insert(index)
        } catch { /* Wait for a tracked frame with measured depth. */  }
      }
      return Double(sectors.count) / 24
    }

    /// The drone is put down facing away from the person, so it looks where the phone looks.
    func placement() -> (reference: SpinScan.Keyframe, heading: Double)? {
      guard let frame = session()?.currentFrame, case .normal = frame.camera.trackingState else {
        return nil
      }
      var current = SpinCapture(origin: frame.timestamp)
      guard (try? append(frame, to: &current)) != nil, let reference = current.frames.first
      else { return nil }
      let back = frame.camera.transform.columns.2
      return (reference, atan2(Double(back.x), Double(back.z)))
    }

    func finish(directory: URL) async throws -> SpinRoom {
      guard let capture else { throw CaptureError.incomplete }
      let sidecar = ScanSidecars(capture: directory).meshURL
      return try await Task.detached {
        let data = try ScanMetadata.read(sidecar, limit: ScanMesh.maximumEncodedBytes)
        return try capture.prepare(mesh: ScanMesh(data: data))
      }.value
    }

    private func append(_ frame: ARFrame, to capture: inout SpinCapture) throws {
      let image = frame.capturedImage
      guard let lidar = frame.sceneDepth, let confidence = lidar.confidenceMap,
        CVPixelBufferGetPlaneCount(image) == 2,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
      else { throw CaptureError.invalidFrame }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      let depth = lidar.depthMap
      let w = CVPixelBufferGetWidth(depth)
      let h = CVPixelBufferGetHeight(depth)
      let width = CVPixelBufferGetWidthOfPlane(image, 0)
      let height = CVPixelBufferGetHeightOfPlane(image, 0)
      let row = CVPixelBufferGetBytesPerRowOfPlane(image, 0)
      guard
        let base = CVPixelBufferGetBaseAddressOfPlane(image, 0)?.assumingMemoryBound(
          to: UInt8.self),
        imageSize(width, height), imageSize(w, h), row >= width, width * h == height * w
      else { throw CaptureError.invalidFrame }
      // Match the LiDAR resolution and scale the calibration, preserving the raw sensor axes.
      var luma = [UInt8](repeating: 0, count: w * h)
      for y in 0..<h {
        let sy = (2 * y + 1) * height / (2 * h)
        for x in 0..<w { luma[y * w + x] = base[sy * row + (2 * x + 1) * width / (2 * w)] }
      }
      let k = frame.camera.intrinsics
      let scale = Double(w) / Double(width)
      let m = frame.camera.transform
      let transform = (0..<16).map { Double(m[$0 % 4][$0 / 4]) }
      let ref = DepthReference(file: "frame.f32z", confidence: "mask.u8z", width: w, height: h)
      let camera = CaptureFrame(
        index: capture.frames.count, timestamp: frame.timestamp - capture.origin,
        transform: transform,
        intrinsics: [
          Double(k[0][0]) * scale, 0, Double(k[2][0]) * scale,
          0, Double(k[1][1]) * scale, Double(k[2][1]) * scale, 0, 0, 1,
        ],
        imageWidth: w, imageHeight: h, trackingState: "normal", depth: ref)
      try capture.append(
        camera, luma: luma, depth: DepthCodec.depth.encode(depth, width: w, height: h),
        mask: DepthCodec.confidence.encode(confidence, width: w, height: h), relativeError: error)
    }
  }

  extension DroneServices {
    static func neoMission(
      flow: DroneFlow, room: SpinRoom?, explorer: any FlightExplorer,
      preview: PreviewSender?, advisor: (any MissionAdvisor)?,
      map: (@Sendable () async -> (any MissionMap & Sendable)?)?, doors: (any DoorWatch)?
    ) -> DroneMission {
      let aircraft = Neo2Drone(ble: PhoneBLE(), udp: PhoneUDP())
      return DroneMission(
        aircraft: aircraft, tracking: DroneTracker(cameraOffset: aircraft.profile.cameraOffset), explorer: explorer, decoder: PhoneHEVC(),
        preview: preview, flow: flow, ceiling: room?.flightCeiling, advisor: advisor, map: map,
        doors: doors)
    }
  }
#endif
