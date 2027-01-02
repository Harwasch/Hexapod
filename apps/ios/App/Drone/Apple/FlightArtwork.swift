#if os(iOS) && canImport(SwiftUI)
  import SwiftUI

  // Presentation only. These previews neither consume nor produce aircraft events.
  enum RecoveryPreview: String {
    case blocked = "Ground blocked"
    case reconnect = "Reconnecting"
    case unknown = "Landing unconfirmed"
    var offline: Bool { self != .blocked }
  }

  struct AircraftImage {
    var point: World
    var bearing: Double
    static func demo(_ stage: DroneStage, time: Double, home: World, from: Self?) -> Self {
      func eased(_ duration: Double) -> Double {
        let t = min(1, max(0, time / duration))
        return t * t * (3 - 2 * t)
      }
      var pose = Self(point: World(home.x, 1.32, home.z), bearing: 0.95)
      switch stage {
      case .ready: pose.point.y = 0.06
      case .launch: pose.point.y = 0.06 + 1.26 * eased(1.2)
      case .turn: pose.bearing += 2 * .pi * eased(1.9)
      case .explore:
        pose.point.x += 0.36 * sin(.pi * min(1, time / 6))
        pose.point.z += (-0.56 - home.z) * eased(6)
        pose.bearing += 0.57 * eased(6)
      case .home, .low:
        if let from {
          pose.point = from.point + (pose.point - from.point) * eased(1.8)
          pose.bearing = from.bearing
        }
      case .land:
        pose = from ?? pose
        pose.point.y += (0.06 - pose.point.y) * eased(2.1)
      case .paused, .lost, .stop: pose = from ?? pose
      default: break
      }
      return pose
    }
  }

  struct LastSeen: View {
    let point: CGPoint

    var body: some View {
      Circle().strokeBorder(HexStyle.caution, lineWidth: 2)
        .frame(width: 22, height: 22)
        .overlay(Circle().fill(HexStyle.caution).frame(width: 6, height: 6))
        .overlay {
          Text("Last seen").font(.instrument(.body, strong: true)).fixedSize()
            .padding(.horizontal, 10).padding(.vertical, 5).cameraGlass().offset(y: 34)
        }
        .position(point).allowsHitTesting(false)
        .accessibilityElement(children: .ignore).accessibilityLabel("Last seen")
    }
  }

  struct AskedArea: View {
    let outline: [CGPoint]
    let name: String
    let layout: FlightLayout

    var body: some View {
      let shape = Path { p in
        p.addLines(outline)
        p.closeSubpath()
      }
      ZStack {
        shape.fill(HexStyle.caution.opacity(0.18))
        shape.stroke(.black.opacity(0.48), lineWidth: 5)
        shape.stroke(HexStyle.caution, lineWidth: 2.5)
        if let arrow = layout.arrow(to: outline) {
          Image(systemName: "arrow.right").font(.system(size: 17, weight: .bold))
            .rotationEffect(.radians(arrow.radians))
            .foregroundStyle(HexStyle.caution).frame(width: 32, height: 32)
            .background(HexStyle.bg.opacity(0.85), in: Circle())
            .position(arrow.point)
        }
      }.allowsHitTesting(false).accessibilityElement(children: .ignore)
        .accessibilityLabel("Proposed area, " + name)
    }
  }

  struct FlightArtwork: View {
    let camera: RoomViewpoint
    let aircraft: AircraftImage
    let floor: Double
    let ahead: WayAhead?
    let stage: DroneStage
    let preview: RecoveryPreview?
    let phase: Double
    let boxOffset: Double
    private let ink = HexStyle.ink
    private let warm = HexStyle.caution
    private var pin: CGPoint { camera.project(aircraft.point) }
    private var foot: CGPoint { camera.project(World(aircraft.point.x, floor, aircraft.point.z)) }
    private var symbol: String? {
      if let preview {
        return preview == .unknown ? "questionmark" : preview == .reconnect ? "wifi" : nil
      }
      switch stage {
      case .low: return "battery.25percent"
      case .stop: return "stop.fill"
      case .lock: return "viewfinder"
      default: return nil
      }
    }
    var body: some View {
      ZStack {
        Canvas { context, _ in
          footprint(&context)
          if let points = ahead?.points, let next = points.last {
            let path = Path { $0.addLines([pin] + points.map(camera.project)) }
            let end = camera.project(next)
            let ring = Path(ellipseIn: CGRect(x: end.x - 11, y: end.y - 11, width: 22, height: 22))
            context.stroke(path, with: .color(.black.opacity(0.6)), lineWidth: 5)
            context.stroke(path, with: .color(HexStyle.live),
              style: StrokeStyle(lineWidth: 3, lineCap: .round, dash: [6, 6]))
            context.fill(ring, with: .color(HexStyle.bg.opacity(0.85)))
            context.stroke(ring, with: .color(HexStyle.live), lineWidth: 2)
            context.fill(Path(ellipseIn: CGRect(x: end.x - 3, y: end.y - 3, width: 6, height: 6)),
              with: .color(HexStyle.live))
          }
          if preview == nil && [.turn, .lock, .explore].contains(stage) { cone(&context) }
          model(&context)
        }
        if let symbol {
          Image(systemName: symbol).font(.system(size: 20, weight: .medium))
            .foregroundStyle(stage == .lost || stage == .low || preview == .unknown ? warm : ink)
            .frame(width: 42, height: 42)
            .background(Color(white: 0.1).opacity(0.92), in: Circle())
            .overlay(Circle().stroke(.white.opacity(0.26)))
            .position(x: pin.x, y: pin.y - 68)
        }
      }.allowsHitTesting(false).accessibilityHidden(true)
    }
    private func footprint(_ context: inout GraphicsContext) {
      let p = foot
      let deck = sin(camera.tilt)
      let scale = camera.sampleScale
      func oval(_ radius: Double) -> Path {
        Path(
          ellipseIn: CGRect(
            x: p.x - radius, y: p.y - radius * deck, width: 2 * radius, height: 2 * radius * deck))
      }
      let r = scale * (0.23 + 0.08 * max(0, aircraft.point.y - floor))
      var shadow = context
      shadow.translateBy(x: p.x, y: p.y)
      shadow.scaleBy(x: 1, y: deck)
      shadow.fill(
        Path(ellipseIn: CGRect(x: -r, y: -r, width: 2 * r, height: 2 * r)),
        with: .radialGradient(
          Gradient(colors: [.black.opacity(0.72), .clear]), center: .zero, startRadius: 0,
          endRadius: r))
      if [.ready, .launch, .land].contains(stage) || preview == .blocked {
        context.stroke(oval(scale * 0.30), with: .color(ink.opacity(0.45)), lineWidth: 1.8)
        context.stroke(
          oval(scale * 0.235), with: .color(preview == .blocked ? warm : ink),
          style: StrokeStyle(lineWidth: 1.8, dash: [14, 4]))
      }
      if preview == nil && [.turn, .lock, .explore].contains(stage) {
        context.stroke(oval(scale * 0.12), with: .color(ink.opacity(0.6)), lineWidth: 1.8)
      }
      if stage == .stop {
        let radius = scale * (0.32 + 0.045 * cos(phase * 4))
        context.stroke(oval(radius), with: .color(ink.opacity(0.9)), lineWidth: 1.8)
        context.stroke(oval(radius + scale * 0.09), with: .color(ink.opacity(0.5)), lineWidth: 1.8)
      }
      if stage != .ready {
        context.stroke(
          Path { $0.addLines([pin, p]) }, with: .color(ink.opacity(0.78)),
          style: StrokeStyle(lineWidth: 1.5, lineCap: .round, dash: [2, 5]))
      }
      if preview == .blocked {
        var box = context
        box.translateBy(x: p.x + boxOffset, y: p.y)
        func face(_ xy: [CGPoint], _ color: Color) {
          box.fill(
            Path {
              $0.addLines(xy)
              $0.closeSubpath()
            }, with: .color(color))
        }
        let a = CGPoint(x: -26, y: -25)
        let b = CGPoint(x: 27, y: -26)
        let c = CGPoint(x: 9, y: -12)
        face(
          [a, CGPoint(x: -7, y: -37), b, c],
          Color(red: 227 / 255, green: 186 / 255, blue: 135 / 255))
        face(
          [a, c, CGPoint(x: 9, y: 12), CGPoint(x: -26, y: -1)],
          Color(red: 180 / 255, green: 119 / 255, blue: 80 / 255))
        face(
          [c, b, CGPoint(x: 27, y: -2), CGPoint(x: 9, y: 12)],
          Color(red: 137 / 255, green: 83 / 255, blue: 54 / 255))
        for sign in [-1.0, 1.0] {
          box.stroke(
            Path {
              $0.addLines([
                CGPoint(x: 43 * sign, y: -8), CGPoint(x: 53 * sign, y: -1),
                CGPoint(x: 43 * sign, y: 6),
              ])
            }, with: .color(warm), lineWidth: 3)
        }
      } else if stage == .land {
        for i in [0.0, 9.0] {
          let y = pin.y + (p.y - pin.y) * 0.64 + i
          context.stroke(
            Path {
              $0.addLines([
                CGPoint(x: p.x - 9, y: y - 4), CGPoint(x: p.x, y: y + 2),
                CGPoint(x: p.x + 9, y: y - 4),
              ])
            }, with: .color(ink), lineWidth: 2.5)
        }
      }
    }

    private func cone(_ context: inout GraphicsContext) {
      let a = aircraft.bearing
      func ray(_ x: Double, _ depth: Double, _ y: Double) -> CGPoint {
        camera.project(
          aircraft.point + World(x * cos(a) - depth * sin(a), y, -x * sin(a) - depth * cos(a)))
      }
      let lens = ray(0, 0.16, 0)
      let corners = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)].map { x, y in
        ray(
          0.8 * x * 0.62, 0.16 + 0.62 * (cos(0.26) + y * 0.533 * sin(0.26)),
          0.62 * (-0.257 + y * 0.533 * cos(0.26)))
      }
      for i in 0..<4 {
        let path = Path { $0.addLines([lens, corners[i], corners[(i + 1) % 4]]) }
        context.fill(
          path,
          with: .color(
            Color(red: 1, green: 252 / 255, blue: 230 / 255).opacity(i == 2 ? 0.19 : 0.09)))
        context.stroke(path, with: .color(ink.opacity(0.55)), lineWidth: 1)
      }
    }

    private func model(_ context: inout GraphicsContext) {
      let a = aircraft.bearing - camera.yaw
      let k = camera.sampleScale * 0.39 / 260
      let spin = stage != .ready
      let shell = GraphicsContext.Shading.linearGradient(
        Gradient(stops: [
          .init(color: Color(red: 254 / 255, green: 1, blue: 248 / 255), location: 0),
          .init(color: Color(red: 205 / 255, green: 210 / 255, blue: 206 / 255), location: 0.65),
          .init(color: Color(red: 134 / 255, green: 141 / 255, blue: 137 / 255), location: 1),
        ]),
        startPoint: CGPoint(x: -39, y: -106), endPoint: CGPoint(x: -16, y: 116))
      // Horizontal cross sections use the same X/Z basis and Y displacement as the cloud.
      func deck(_ h: Double, _ source: GraphicsContext) -> GraphicsContext {
        var c = source
        c.translateBy(x: pin.x, y: pin.y - h * k * cos(camera.tilt))
        c.scaleBy(x: k, y: k * sin(camera.tilt))
        c.rotate(by: .radians(-a))
        return c
      }
      let fans = [(-66.0, -66.0), (66.0, -66.0), (-66.0, 66.0), (66.0, 66.0)]
      for h in [-15.0, -7.0, 0.0] {
        for (i, fan) in fans.enumerated() {
          var c = deck(h, context)
          c.translateBy(x: fan.0, y: fan.1)
          let rim = Path(ellipseIn: CGRect(x: -62, y: -62, width: 124, height: 124))
          if h == -15 { c.fill(rim, with: .color(.black.opacity(0.68))) }
          c.stroke(rim, with: h == 0 ? shell : .color(Color(white: 0.08)), lineWidth: 8)
          if h != 0 { continue }
          for d in [-39.0, 39.0] {
            c.stroke(
              Path { $0.addLines([CGPoint(x: -45, y: d), CGPoint(x: 45, y: -d)]) },
              with: .color(Color(white: 0.32)), lineWidth: 5)
          }
          if spin {
            c.fill(
              Path(ellipseIn: CGRect(x: -51, y: -51, width: 102, height: 102)),
              with: .color(ink.opacity(0.31)))
          }
          let speed = fan.0 * fan.1 > 0 ? 710.0 : -710.0
          c.rotate(by: .degrees(Double(i) * 62 + (spin ? phase * speed : 0)))
          c.fill(
            Path { blade in
              blade.move(to: CGPoint(x: 0, y: 6))
              blade.addQuadCurve(to: CGPoint(x: -55, y: -9), control: CGPoint(x: -48, y: 9))
              blade.addLine(to: CGPoint(x: -43, y: -16))
              blade.addLine(to: CGPoint(x: 0, y: -5))
              blade.addQuadCurve(to: CGPoint(x: 55, y: 9), control: CGPoint(x: 44, y: -9))
              blade.addLine(to: CGPoint(x: 43, y: 16))
              blade.closeSubpath()
            }, with: shell)
          let hub = Path(ellipseIn: CGRect(x: -10, y: -10, width: 20, height: 20))
          c.fill(hub, with: .color(ink))
          c.stroke(hub, with: .color(Color(white: 0.35)), lineWidth: 3)
        }
      }
      for h in stride(from: -26.0, through: 22, by: 6) {
        var c = deck(h, context)
        c.fill(
          Path(roundedRect: CGRect(x: -39, y: -123, width: 78, height: 235), cornerRadius: 26),
          with: .color(Color(white: h > 8 ? 0.53 : 0.16)))
      }
      var c = deck(26, context)
      let body = Path(
        roundedRect: CGRect(x: -39, y: -106, width: 78, height: 222), cornerRadius: 26)
      c.fill(body, with: shell)
      c.stroke(body, with: .color(ink), lineWidth: 3)
      let panel = Path(
        roundedRect: CGRect(x: -28, y: -35, width: 56, height: 132), cornerRadius: 15)
      c.fill(panel, with: shell)
      c.stroke(panel, with: .color(.gray), lineWidth: 3)
      for y in [-72.0, -64.0, -56.0] {
        c.fill(Path(CGRect(x: -20, y: y, width: 40, height: 4)), with: .color(Color(white: 0.4)))
      }
      c.fill(
        Path(ellipseIn: CGRect(x: -11, y: 49, width: 22, height: 22)),
        with: .color(Color(white: 0.32)))
      c.stroke(
        Path { $0.addLines([CGPoint(x: -14, y: 38), CGPoint(x: 14, y: 38)]) },
        with: .color(stage == .low ? warm : ink), style: StrokeStyle(lineWidth: 6, dash: [5, 3]))
    }
  }
#endif
