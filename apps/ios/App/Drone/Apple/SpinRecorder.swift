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
    private var tilted = false
    private var translated = false
    private var approaching = false
    private var approach = [SpinScan.Keyframe]()
    private var progress: Double {
      Double(min(24, sectors.count) + (tilted ? 1 : 0) + (translated ? 1 : 0)) / 26
    }
    /// The camera screen's own session. It can be replaced until the spin starts.
    private let session: @MainActor () -> ARSession?
    init(relativeDepthError: Double, session: @escaping @MainActor () -> ARSession?) {
      self.session = session
      self.error = relativeDepthError
    }

    func phoneImage() -> CGImage? {
      guard let frame = session()?.currentFrame else { return nil }
      if approaching, case .normal = frame.camera.trackingState,
        let previous = approach.last ?? capture?.frames.last,
        frame.timestamp - previous.picture.time >= 0.15
      {
        let p = frame.camera.transform.columns.3
        let now = World(Double(p.x), Double(p.y), Double(p.z))
        if SpinRegistration.length(now - previous.depth.camera.position) >= 0.05 {
          var next = SpinCapture(origin: frame.timestamp)
          if (try? append(frame, to: &next)) != nil, let key = next.frames.first {
            if approach.count == 10 { approach.removeFirst() }
            approach.append(key)
          }
        }
      }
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
      tilted = false
      translated = false
      approach.removeAll()
      approaching = false
    }

    /// Keep overlapping pictures through a half circle and repeated headings after translation.
    func observe() -> Double {
      guard let frame = session()?.currentFrame, case .normal = frame.camera.trackingState else {
        start()
        return 0
      }
      guard frame.timestamp - lastTime >= 0.1 else { return progress }
      let axis = frame.camera.transform.columns.2
      guard axis.x.isFinite, axis.z.isFinite else { return progress }
      let angle = atan2(Double(axis.x), Double(axis.z))
      let index = (Int(floor(24 * angle / Double.pi)) + 24) % 48
      let p = frame.camera.transform.columns.3
      let moved =
        capture?.frames.last.map {
          SpinRegistration.length(
            $0.depth.camera.position - World(Double(p.x), Double(p.y), Double(p.z))) >= 0.12
        } ?? true
      if !sectors.contains(index) || moved || frame.timestamp - lastTime >= 0.5 {
        do {
          if capture == nil { capture = SpinCapture(origin: frame.timestamp) }
          guard var next = capture else { return 0 }
          next.thinNative()
          try append(frame, to: &next)
          capture = next
          lastTime = frame.timestamp
          if abs(axis.y) < 0.8 { sectors.insert(index) }
          if axis.y < -0.20 { tilted = true }
          if let a = next.frames.first?.depth.camera.position,
            hypot(a.x - Double(p.x), a.z - Double(p.z)) >= 0.35
          {
            translated = true
          }
          if next.frames.count >= 110 && progress < 1 { start() }
        } catch { /* wait for a usable camera picture */  }
      }
      return progress
    }

    /// The drone is put down facing away from the person, so it looks where the phone looks.
    func placement() -> (
      reference: SpinScan.Keyframe, heading: Double, approach: [SpinScan.Keyframe]
    )? {
      guard let frame = session()?.currentFrame, case .normal = frame.camera.trackingState else {
        return nil
      }
      var current = SpinCapture(origin: frame.timestamp)
      guard (try? append(frame, to: &current)) != nil, let reference = current.frames.first
      else { return nil }
      let m = frame.camera.transform
      let back = m.columns.2.y > 0.9 ? -m.columns.1 : m.columns.2
      guard let input = capture?.frames else { return nil }
      let extra = approach.filter { $0.picture.time < reference.picture.time }
      let measured = SpinPictures.measure(Array(input.suffix(2)) + extra + [reference])
      guard let last = measured.last else { return nil }
      return (
        last, atan2(Double(back.x), Double(back.z)), Array(measured.dropLast().suffix(extra.count))
      )
    }

    func finish(directory: URL) async throws -> SpinRoom {
      guard let capture else { throw CaptureError.incomplete }
      approaching = true
      let sidecar = ScanSidecars(capture: directory).meshURL
      return try await Task.detached {
        guard FileManager.default.fileExists(atPath: sidecar.path) else {
          return try capture.prepare(mesh: nil)
        }
        let data = try ScanMetadata.read(sidecar, limit: ScanMesh.maximumEncodedBytes)
        let mesh = try ScanMesh(data: data)
        return try capture.prepare(mesh: mesh.faces.isEmpty ? nil : mesh)
      }.value
    }

    private func append(_ frame: ARFrame, to capture: inout SpinCapture) throws {
      let image = frame.capturedImage
      guard CVPixelBufferGetPlaneCount(image) == 2,
        CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess
      else { throw CaptureError.invalidFrame }
      defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
      let width = CVPixelBufferGetWidthOfPlane(image, 0)
      let height = CVPixelBufferGetHeightOfPlane(image, 0)
      let row = CVPixelBufferGetBytesPerRowOfPlane(image, 0)
      guard
        let base = CVPixelBufferGetBaseAddressOfPlane(image, 0)?.assumingMemoryBound(
          to: UInt8.self),
        imageSize(width, height), row >= width
      else { throw CaptureError.invalidFrame }
      let w = min(1920, width, 1440 * width / height)
      let h = max(1, Int((Double(height * w) / Double(width)).rounded()))
      var ref: DepthReference?
      var values: Data?
      var mask: Data?
      if let scene = frame.sceneDepth, let confidence = scene.confidenceMap {
        let depth = scene.depthMap
        let dw = CVPixelBufferGetWidth(depth)
        let dh = CVPixelBufferGetHeight(depth)
        if dw * h == dh * w, imageSize(dw, dh) {
          values = try DepthCodec.depth.encode(depth, width: dw, height: dh)
          mask = try DepthCodec.confidence.encode(confidence, width: dw, height: dh)
          ref = DepthReference(file: "frame.f32z", confidence: "mask.u8z", width: dw, height: dh)
        }
      }
      var luma = [UInt8](repeating: 0, count: w * h)
      for y in 0..<h {
        let sy = (2 * y + 1) * height / (2 * h)
        for x in 0..<w { luma[y * w + x] = base[sy * row + (2 * x + 1) * width / (2 * w)] }
      }
      let k = frame.camera.intrinsics
      let scale = Double(w) / Double(width)
      let m = frame.camera.transform
      let transform = (0..<16).map { Double(m[$0 % 4][$0 / 4]) }
      let camera = CaptureFrame(
        index: capture.frames.count, timestamp: frame.timestamp - capture.origin,
        transform: transform,
        intrinsics: [
          Double(k[0][0]) * scale, 0, Double(k[2][0]) * scale,
          0, Double(k[1][1]) * scale, Double(k[2][1]) * scale, 0, 0, 1,
        ],
        imageWidth: w, imageHeight: h, trackingState: "normal", depth: ref)
      try capture.append(camera, luma: luma, depth: values, mask: mask, relativeError: error)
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
        aircraft: aircraft, tracking: DroneTracker(cameraOffset: aircraft.profile.cameraOffset),
        explorer: explorer, decoder: PhoneHEVC(),
        preview: preview, flow: flow, ceiling: room?.flightCeiling, advisor: advisor, map: map,
        doors: doors)
    }
  }
#endif
