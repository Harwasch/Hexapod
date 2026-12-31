#if os(iOS)
  import LiveSplat
  @preconcurrency import MetalKit
  import QuartzCore
  import SwiftUI
  import UIKit
  import simd

  @MainActor struct ScanTurntable: UIViewRepresentable {
    let source: ScanTurntableSource
    let state: AfterStop
    let photos: [Int: CGImage]
    let viewer: PlaceViewer
    let camera: PreviewCamera
    let drawing: AfterStop.Drawing
    let trace: PreviewTrace?
    let onFirstFrame: @MainActor () -> Void

    func makeUIView(context: Context) -> Surface {
      trace?.mark("mounted start")
      return Surface(source: source, viewer: viewer, camera: camera, trace: trace, onFirstFrame: onFirstFrame)
    }

    func updateUIView(_ view: Surface, context: Context) {
      view.update(state: state, photos: photos, drawing: drawing)
    }

    static func dismantleUIView(_ view: Surface, coordinator: ()) { view.stop() }

    /// One clock for the mesh and its projected overlays. The renderer owns
    /// the Metal surface. Nothing advances on a paused or detached view.
    @MainActor final class Surface: UIView, @preconcurrency MTKViewDelegate {
      private let source: ScanTurntableSource
      private let viewer: PlaceViewer
      private let previewCamera: PreviewCamera
      private let metal: MTKView
      private let queue: (any MTLCommandQueue)?
      private let fill = CAGradientLayer()
      private let line = CAShapeLayer()
      private let marker = CALayer()
      private let frames: [CALayer]
      private var state: AfterStop?
      private var drawing = AfterStop.Drawing.hidden
      private var orbit = SplatOrbit()
      private var lastTime: CFTimeInterval?
      private var travel: Double = 0
      private let focal: Float = 1.9
      private let trace: PreviewTrace?
      private var retry = DrawRetry()
      private var waitingForFrame = false
      private var redrawAfterFrame = false
      private var pendingDraw = false
      private var onFirstFrame: (@MainActor () -> Void)?

      init(source: ScanTurntableSource, viewer: PlaceViewer, camera: PreviewCamera, trace: PreviewTrace?,
        onFirstFrame: @escaping @MainActor () -> Void) {
        self.trace = trace
        self.onFirstFrame = onFirstFrame
        previewCamera = camera
        self.source = source
        self.viewer = viewer
        let metal = MTKView(frame: .zero, device: MTLCreateSystemDefaultDevice())
        self.metal = metal
        queue = metal.device?.makeCommandQueue()
        frames = source.path.photos.map { _ in
          let frame = CALayer()
          frame.isHidden = true
          return frame
        }
        super.init(frame: .zero)
        marker.isHidden = true
        orbit.center = source.center
        orbit.pitch = 0.45
        orbit.yaw = 0.45
        clipsToBounds = true
        metal.isPaused = true
        metal.enableSetNeedsDisplay = false
        metal.preferredFramesPerSecond = 30
        metal.colorPixelFormat = .bgra8Unorm
        metal.isUserInteractionEnabled = false
        metal.delegate = self
        addSubview(metal)
        let ink = UIColor(HexStyle.ink).cgColor
        let dim = UIColor.black.withAlphaComponent(0.32).cgColor
        fill.colors = [dim, dim, UIColor.black.cgColor, UIColor.black.cgColor]
        metal.layer.mask = fill
        line.fillColor = nil
        line.strokeColor = ink
        line.lineWidth = 1.25
        layer.addSublayer(line)
        for frame in frames {
          frame.bounds = CGRect(origin: .zero, size: ScanPath.photoSize)
          frame.contentsGravity = .resizeAspectFill
          frame.masksToBounds = true
          frame.cornerRadius = 3
          frame.backgroundColor = UIColor(HexStyle.bg).cgColor
          frame.borderColor = ink
          frame.borderWidth = 1
          layer.addSublayer(frame)
        }
        marker.bounds = CGRect(x: 0, y: 0, width: 8, height: 8)
        marker.cornerRadius = 4
        marker.backgroundColor = ink
        marker.borderColor = UIColor(HexStyle.bg).cgColor
        marker.borderWidth = 1
        layer.addSublayer(marker)
        isAccessibilityElement = true
        accessibilityIdentifier = "build.rendering"
        accessibilityLabel = source.surface == .mesh ? "3D scan" : "Camera path"
        addGestureRecognizer(UIPanGestureRecognizer(target: self, action: #selector(drag(_:))))
        addGestureRecognizer(UIPinchGestureRecognizer(target: self, action: #selector(zoom(_:))))
      }

      required init?(coder: NSCoder) { return nil }

      override func layoutSubviews() {
        super.layoutSubviews()
        guard bounds.width > 0, bounds.height > 0 else { return }
        if metal.frame != bounds { retry.reset() }
        if metal.frame != bounds && !viewer.moved {
          let aspect = Float(bounds.width / bounds.height)
          let scale = focal / min(1, aspect)
          orbit.distance = source.radius * sqrt(1 + scale * scale) * 1.08
        }
        metal.frame = bounds
        metal.contentScaleFactor = 1.5
        fill.frame = metal.bounds
        redraw()
      }

      override func didMoveToWindow() {
        super.didMoveToWindow()
        if window != nil { trace?.mark("mounted end") }
        retry.reset()
        schedule()
      }

      func update(state: AfterStop, photos: [Int: CGImage], drawing: AfterStop.Drawing) {
        if self.drawing == .hidden && drawing != .hidden { retry.reset() }
        let changed = self.state != state || self.drawing != drawing
        self.state = state
        self.drawing = drawing
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for (i, index) in source.path.photos.enumerated() { frames[i].contents = photos[index] }
        CATransaction.commit()
        if changed { schedule() }
      }

      func stop() {
        drawing = .hidden
        metal.isPaused = true
        metal.delegate = nil
        onFirstFrame = nil
      }

      private func schedule() {
        lastTime = nil
        // Run the display link only after the initial draw or retry has succeeded.
        let turn = drawing == .turning && window != nil && !viewer.moved
          && onFirstFrame == nil && retry.failures == 0
        metal.isPaused = !turn
        redraw()
      }

      private func redraw() {
        // A still view has no display link. Coalesce layout and input changes
        // and draw explicitly once the view has joined the window.
        guard drawing != .hidden, window != nil, metal.isPaused, !pendingDraw,
          let delay = retry.delay else { return }
        if waitingForFrame { redrawAfterFrame = true; return }
        pendingDraw = true
        Task { @MainActor [weak self] in
          try? await Task.sleep(for: .milliseconds(delay))
          guard let self else { return }
          pendingDraw = false
          guard drawing != .hidden, window != nil, metal.isPaused else { return }
          metal.draw()
        }
      }

      private func failedDraw() {
        waitingForFrame = false
        metal.isPaused = true
        retry.failed()
        trace?.mark("draw failed")
        redraw()
      }

      private func presented() {
        waitingForFrame = false
        guard window != nil, drawing != .hidden else { return }
        retry.reset()
        if let onFirstFrame {
          trace?.record("first frame end")
          self.onFirstFrame = nil
          accessibilityIdentifier = "viewer.canvas"
          onFirstFrame()
        }
        if drawing == .turning && !viewer.moved { schedule() }
        else if redrawAfterFrame { redraw() }
      }

      override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        super.touchesBegan(touches, with: event)
        viewer.didMove()
        schedule()
      }

      @objc private func drag(_ gesture: UIPanGestureRecognizer) {
        viewer.didMove()
        let delta = gesture.translation(in: self)
        gesture.setTranslation(.zero, in: self)
        if gesture.numberOfTouches > 1 {
          orbit.pan(x: Float(delta.x), y: Float(delta.y), viewportHeight: Float(bounds.height), focal: focal)
        } else { orbit.drag(x: Float(delta.x), y: Float(delta.y)) }
        redraw()
      }

      @objc private func zoom(_ gesture: UIPinchGestureRecognizer) {
        viewer.didMove()
        orbit.zoom(factor: Float(gesture.scale))
        gesture.scale = 1
        redraw()
      }

      func mtkView(_ view: MTKView, drawableSizeWillChange size: CGSize) { redraw() }

      func draw(in view: MTKView) {
        guard let state, drawing != .hidden, window != nil, bounds.width > 0, bounds.height > 0,
          !waitingForFrame, retry.delay != nil else { return }
        redrawAfterFrame = false
        if onFirstFrame != nil { trace?.mark("first frame start") }
        if drawing == .turning && !viewer.moved {
          let now = CACurrentMediaTime()
          let delta = min(0.1, now - (lastTime ?? now))
          lastTime = now
          orbit.yaw += Float(delta) * 0.105
          travel = (travel + delta / 12).truncatingRemainder(dividingBy: 1)
        }
        if source.surface == .mesh {
          previewCamera.focus = viewer.focus
          previewCamera.orbit = orbit
        }
        let p = orbit.pose
        let camera = simd_float4x4(columns: (
          SIMD4(p[0], p[4], p[8], 0), SIMD4(p[1], p[5], p[9], 0),
          SIMD4(p[2], p[6], p[10], 0), SIMD4(p[3], p[7], p[11], 1)))
        let aspect = Float(bounds.width / bounds.height)
        let far = max(100, orbit.distance + source.radius * 4)
        let depth = far / (0.02 - far)
        let projection = simd_float4x4(columns: (
          SIMD4(focal / aspect, 0, 0, 0), SIMD4(0, focal, 0, 0),
          SIMD4(0, 0, depth, -1), SIMD4(0, 0, 0.02 * depth, 0)))
        let matrix = projection * camera.inverse
        if let renderer = source.renderer, let buffers = source.buffers {
          guard let drawable = view.currentDrawable, let command = queue?.makeCommandBuffer() else {
            failedDraw()
            return
          }
          let cuts = source.room.active(eye: SIMD3(p[3], p[7], p[11]), enabled: true)
          renderer.render(to: drawable.texture, command: command, buffers: [buffers],
            projectionView: matrix, cuts: cuts)
          if onFirstFrame != nil || retry.failures > 0 {
            waitingForFrame = true
            command.addCompletedHandler { [weak self] command in
              let completed = command.status == .completed
              Task { @MainActor [weak self] in
                if completed { self?.presented() } else { self?.failedDraw() }
              }
            }
          }
          command.present(drawable)
          command.commit()
        } else if onFirstFrame != nil {
          Task { @MainActor [weak self] in self?.presented() }
        }
        overlays(state, matrix: matrix)
      }

      private func overlays(_ state: AfterStop, matrix: simd_float4x4) {
        func project(_ point: SIMD3<Float>) -> CGPoint? {
          let p = matrix * SIMD4(point, 1)
          guard p.w > 0.02 else { return nil }
          let xy = CGPoint(x: bounds.midX * CGFloat(1 + p.x / p.w), y: bounds.midY * CGFloat(1 - p.y / p.w))
          return ScanPath.fits(xy, in: bounds) ? xy : nil
        }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        // Fill only the projected shape's vertical extent, not the margins.
        if let share = state.fill {
          let r = source.radius, d = orbit.distance
          let height = min(0.5, Double(focal * r / sqrt(max(0.0001, d * d - r * r))) / 2)
          let edge = NSNumber(value: 0.5 + height * (1 - 2 * share))
          fill.locations = [0, edge, edge, 1]
          metal.layer.opacity = 1
        } else {
          fill.locations = [0, 0, 0, 1]
          metal.layer.opacity = 0.72
        }
        let path = source.path
        let last = path.lastIndex(through: state.pathShare)
        let stroke = CGMutablePath()
        var connected = false
        func append(_ point: SIMD3<Float>) {
          guard let xy = project(point) else { connected = false; return }
          if connected { stroke.addLine(to: xy) } else { stroke.move(to: xy) }
          connected = true
        }
        if last >= 0 {
          for i in 0...last { append(path.points[i].position) }
          if let share = state.pathShare, let tip = path.position(at: share) { append(tip) }
        }
        line.path = stroke
        line.opacity = state.status.fraction == nil ? 0.45 : 0.85
        let lit = state.litFrames(frames.count)
        for (i, index) in path.photos.enumerated() {
          let frame = frames[i]
          let originOnly = source.surface == .path && index == 0
          guard index <= last || originOnly, let xy = project(path.points[index].position) else {
            frame.isHidden = true
            continue
          }
          frame.isHidden = false
          frame.position = xy
          frame.opacity = i < lit ? 1 : 0.52
          frame.borderWidth = i < lit ? 2 : 1
        }
        marker.isHidden = true
        if state.status.fraction != nil, last >= 0,
          let point = path.position(at: travel * (state.pathShare ?? 1)), let xy = project(point) {
          marker.position = xy
          marker.isHidden = false
        }
      }
    }
  }
#endif
