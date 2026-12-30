#if os(iOS) && canImport(SwiftUI)
  import DroneKit
  import SwiftUI
  import UniformTypeIdentifiers

  // Local to this file until the redesign's CameraScreen presents DroneScreen.
  private enum DroneStyle {
    enum HexStyle {
      static func rgb(_ color: Int) -> Color {
        Color(
          .sRGB, red: Double(color >> 16) / 255, green: Double(color >> 8 & 255) / 255,
          blue: Double(color & 255) / 255)
      }
      static let bg = rgb(0x0e0f0f), up = rgb(0x191b1b), line = rgb(0x2d3030)
      static let ink = rgb(0xf5f4f0), mute = rgb(0xa7aca8), glass = rgb(0x1c1e1e).opacity(0.88)
      static let live = rgb(0x3fd0c9), rec = rgb(0xff4d4d)
      static let small: CGFloat = 12, large: CGFloat = 20
      enum Size: CGFloat { case caption = 13, body = 15, label = 17, title = 24, display = 40 }
    }
    struct RoundIcon: View {
      let symbol: String
      var body: some View {
        Image(systemName: symbol).font(.system(size: 18, weight: .medium))
          .frame(width: 44, height: 44).cameraGlass()
      }
    }
  }
  extension Font {
    fileprivate static func instrument(_ size: DroneStyle.HexStyle.Size, strong: Bool = false)
      -> Font
    {
      .custom(
        strong ? "InstrumentSans-SemiBold" : "InstrumentSans-Medium",
        size: size.rawValue, relativeTo: size == .display ? .largeTitle : .body)
    }
    fileprivate static func counter(_ size: DroneStyle.HexStyle.Size) -> Font {
      instrument(size).monospacedDigit()
    }
  }
  extension View {
    fileprivate func cameraGlass() -> some View {
      background(DroneStyle.HexStyle.glass, in: Capsule())
        .background(.ultraThinMaterial, in: Capsule())
        .overlay(Capsule().strokeBorder(DroneStyle.HexStyle.ink.opacity(0.08)))
    }
  }

  struct DroneScreen: View {
    private typealias HexStyle = DroneStyle.HexStyle
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduced
    @State private var console: DroneConsole
    @State private var offset: Double = 0
    @GestureState private var sliding: Double = 0
    @GestureState private var orbit: Double = 0
    private var stage: DroneStage { console.stage }
    private var moving: Double { reduced ? 0 : console.tick / 1.2 }
    private var progress: Double {
      switch stage {
      case .scanning, .copy: console.fraction
      case .wifi: 1
      default: console.display.progress.coverage
      }
    }
    init(console: DroneConsole) { _console = State(initialValue: console) }

    var body: some View {
      @Bindable var state = console
      GeometryReader { proxy in
        let size = proxy.size
        let small = size.height < 730
        let camera = viewpoint(size)
        ZStack {
          RadialGradient(
            colors: [HexStyle.rgb(0x282c2b), HexStyle.bg], center: .center,
            startRadius: 0, endRadius: size.height * 0.53)
          Canvas { context, size in
            for x in stride(from: 0.0, to: size.width, by: 22) {
              for y in stride(from: size.height * 0.22, to: size.height * 0.82, by: 22) {
                context.fill(
                  Path(ellipseIn: CGRect(x: x, y: y, width: 1.3, height: 1.3)),
                  with: .color(HexStyle.mute.opacity(0.21)))
              }
            }
          }.accessibilityHidden(true)
          scene(camera)
          if stage == .space { outline(camera) }
          if stage.step == 4, let point = console.display.body?.position {
            marker(point, camera).allowsHitTesting(false)
          }
          if stage.needsStop && stage != .launch { feed(size, small) }
          VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 5) {
              Text("0\(stage.step)").font(.counter(.body)).foregroundStyle(HexStyle.mute)
              ForEach(1...5, id: \.self) { i in
                Capsule().fill(
                  i == stage.step ? HexStyle.ink : i < stage.step ? HexStyle.mute : HexStyle.line
                )
                .frame(width: i == stage.step ? 24 : 14, height: 3)
              }
            }.accessibilityHidden(true)
            Text(console.error ? "Try again" : stage.rawValue)
              .font(.instrument(.display, strong: true)).tracking(-1.8).lineLimit(1)
              .minimumScaleFactor(0.55)
              .accessibilityAddTraits(.isHeader).accessibilityIdentifier("drone.stage")
              .contentTransition(.opacity)
              .animation(reduced ? nil : .easeOut(duration: 0.24), value: stage)
          }.padding(.horizontal, 24).padding(.top, size.height * (small ? 0.13 : 0.15))
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .allowsHitTesting(false)
          HStack {
            if !stage.needsStop && stage != .copy && stage != .done {
              Button {
                console.exit()
                dismiss()
              } label: {
                DroneStyle.RoundIcon(symbol: "xmark")
              }
              .accessibilityLabel("Close").disabled(console.busy)
            }
            Spacer()
            if console.simulated {
              Text("Simulated").font(.instrument(.caption, strong: true))
                .padding(.horizontal, 9).padding(.vertical, 5).cameraGlass()
            }
          }.frame(height: 44).padding(.horizontal, 20)
            .padding(.top, max(proxy.safeAreaInsets.top, size.height * (small ? 0.04 : 0.065)))
            .frame(maxHeight: .infinity, alignment: .top)
          VStack(spacing: small ? 10 : 14) {
            if stage.needsStop || [.scanning, .copy, .wifi, .swap].contains(stage) { metrics }
            controls
          }.padding(.horizontal, 20).padding(
            .bottom, max(proxy.safeAreaInsets.bottom, size.height * (small ? 0.04 : 0.056))
          )
          .frame(maxHeight: .infinity, alignment: .bottom)
        }.frame(width: size.width, height: size.height).clipped()
          .onChange(of: size, initial: true) { _, value in console.viewport = value }
      }
      .ignoresSafeArea().foregroundStyle(HexStyle.ink).buttonStyle(.plain)
      .preferredColorScheme(.dark).statusBarHidden().interactiveDismissDisabled(stage.needsStop)
      .keepScreenAwake(stage != .done && stage != .wifi)
      .onChange(of: phase) { _, value in if value == .background { console.stop(background: true) }
      }
      .onChange(of: stage) { _, value in
        if UIAccessibility.isVoiceOverRunning {
          UIAccessibility.post(notification: .announcement, argument: value.rawValue)
        }
      }
      .onDisappear { console.exit() }
      .task { await console.run() }
      .fileImporter(
        isPresented: $state.picking, allowedContentTypes: [.mpeg4Movie, .quickTimeMovie],
        allowsMultipleSelection: true
      ) { result in
        do { console.imported(try result.get()) } catch { console.error = true }
      }
    }

    private func viewpoint(_ size: CGSize) -> RoomViewpoint {
      let map = stage == .space
      let w = size.width
      let h = size.height
      var scale = map ? min((w - 74) / 5.2, h * 0.072) : min(w * 0.127, h * 0.06)
      var centre = World.zero
      var yaw = map ? 0 : console.heading + orbit + 0.07 * sin(moving * 0.36)
      if let room = console.room {
        let p = room.space.outline
        centre = World((p[0].x + p[2].x) / 2, room.floor, (p[0].y + p[2].y) / 2)
        let width = room.limits[1] + room.limits[3]
        let height = room.limits[0] + room.limits[2]
        if map { yaw = -atan2(room.east.y, room.east.x) }
        scale =
          map
          ? min((w - 74) / width, h * 0.36 / height)
          : min(w * 0.88 / hypot(width, height), h * 0.33 / max(width, height))
      }
      let fill =
        console.isFixture && (stage.needsStop || stage.step == 5)
        ? 0.31 + 0.69 * console.display.progress.coverage : 1
      return RoomViewpoint(
        size: size, centre: centre, sampleScale: scale, yaw: yaw, overhead: map, fraction: fill)
    }

    @ViewBuilder private func scene(_ c: RoomViewpoint) -> some View {
      let size = c.size
      if stage.step == 3 && stage != .place {
        ForEach(0..<3, id: \.self) { i in
          let t = (moving * 0.55 + Double(i) / 3).truncatingRemainder(dividingBy: 1)
          if stage != .missing {
            Circle().stroke(HexStyle.mute.opacity(0.4 * (1 - t)), lineWidth: 1).frame(
              width: size.width * (0.58 + 0.76 * t))
          }
        }
        DroneIllustration(
          pulse: stage == .confirm ? (reduced ? 1 : 1 + 0.35 * cos(moving * 4.2)) : 0
        )
        .frame(width: min(size.width * 0.63, size.height * 0.30))
      } else if stage.step == 1 || stage == .place {
        let tap = stage == .place
        ZStack {
          if console.isFixture {
            DroneDollhouse(
              points: console.points, revision: console.revision,
              camera:
                RoomViewpoint(
                  size: size, sampleScale: size.width * (tap ? 0.75 : 0.725),
                  yaw: tap ? 0.24 : 0.53 + (reduced ? 0 : console.fraction * 2 * Double.pi),
                  overhead: false, fraction: 1,
                  eye: tap ? World(0.3, 1.47, 1.91) : World(0.34, 1.43, 1.21),
                  pitch: tap ? 1.12 : 0.28))
          } else if let phone = console.phone {
            Image(decorative: phone, scale: 1, orientation: .right).resizable().scaledToFill()
              .frame(width: size.width, height: size.height).clipped()
          }
          LinearGradient(
            colors: [
              HexStyle.bg.opacity(0.95), HexStyle.bg.opacity(0.07), HexStyle.bg.opacity(0.88),
            ],
            startPoint: .top, endPoint: .bottom)
          Circle().stroke(HexStyle.ink.opacity(0.45)).frame(width: tap ? 120 : 180)
          Circle().trim(from: 0, to: stage == .scanning ? progress : 0.18)
            .stroke(style: StrokeStyle(lineWidth: 4, lineCap: .round)).rotationEffect(.degrees(-90))
            .frame(width: tap ? 120 : 180)
          if tap && console.isFixture {
            DroneIllustration(pulse: 0).frame(width: size.width * 0.21)
          }
          if !tap { Image(systemName: "plus") }
        }.contentShape(Rectangle()).onTapGesture { location in
          if tap {
            console.action(uv: PlanPoint(location.x / size.width, location.y / size.height))
          }
        }.accessibilityHidden(true)
      } else {
        DroneDollhouse(points: console.points, revision: console.revision, camera: c)
          .contentShape(Rectangle())
          .gesture(
            DragGesture().updating($orbit) { value, state, _ in
              state = value.translation.width * 0.01
            }
            .onEnded { if !c.overhead { console.heading += $0.translation.width * 0.01 } }
          )
          .accessibilityElement().accessibilityLabel("Three dimensional scan")
        if stage == .done || stage == .battery {
          DroneStyle.RoundIcon(symbol: stage == .done ? "checkmark" : "battery.25percent")
            .position(x: size.width / 2, y: size.height * 0.694).accessibilityHidden(true)
        }
      }
    }

    private func marker(_ point: World, _ view: RoomViewpoint) -> some View {
      let p = view.project(point)
      let floor = view.project(World(point.x, view.centre.y, point.z))
      let forward = console.display.body?.rotateRay(World(0, 0, -1)) ?? World(0, 0, -1)
      let nose = view.project(point + forward)
      let angle =
        console.isFixture
        ? (stage == .turn && !reduced ? console.fraction * 360 : -35)
        : atan2(nose.x - p.x, p.y - nose.y) * 180 / Double.pi
      return ZStack {
        Path { path in
          path.move(to: p)
          path.addLine(to: floor)
        }.stroke(style: StrokeStyle(dash: [3, 3]))
        ZStack {
          if stage.needsStop && stage != .lost {
            Path { path in
              path.move(to: .zero)
              path.addLine(to: CGPoint(x: -44, y: -64))
              path.addQuadCurve(to: CGPoint(x: 44, y: -64), control: CGPoint(x: 0, y: -92))
              path.closeSubpath()
            }.fill(HexStyle.ink.opacity(0.2)).frame(width: 0, height: 0)
          }
          Circle().fill(HexStyle.bg.opacity(0.3)).overlay(Circle().stroke(.white.opacity(0.45)))
            .frame(width: 52)
          Image(systemName: "location.north.fill").foregroundStyle(HexStyle.bg)
            .frame(width: 32, height: 32).background(HexStyle.ink, in: Circle())
        }.rotationEffect(.degrees(angle)).position(p)
      }.accessibilityHidden(true)
    }

    @ViewBuilder private func feed(_ size: CGSize, _ small: Bool) -> some View {
      let width: Double = small ? 112 : 144
      let target = CGSize(width: width, height: width * 2 / 3)
      if console.isFixture || console.display.picture?.rgb != nil {
        ZStack(alignment: .topLeading) {
          if console.isFixture {
            DroneDollhouse(
              points: console.points, revision: console.revision,
              camera: RoomViewpoint(
                size: target, sampleScale: width * 0.625, yaw: 0.58 + 0.22 * sin(moving),
                overhead: false, fraction: 1,
                eye: console.display.body?.position, pitch: 0.26))
          } else if let frame = console.display.picture?.cgImage {
            Image(decorative: frame, scale: 1).resizable().scaledToFill().frame(
              width: width, height: target.height)
          }
          HStack(spacing: 5) {
            Circle().fill(HexStyle.live).frame(width: 7, height: 7)
            Text("Live").font(.instrument(.caption, strong: true))
          }.padding(.vertical, 3).padding(.horizontal, 7).cameraGlass().padding(6)
        }.frame(width: width, height: target.height).background(HexStyle.up)
          .clipShape(RoundedRectangle(cornerRadius: 12))
          .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.25)))
          .padding(.trailing, 20).padding(.bottom, size.height * (small ? 0.29 : 0.27))
          .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing)
          .accessibilityLabel("Live drone camera")
      }
    }

    private func outline(_ camera: RoomViewpoint) -> some View {
      let x = camera.size.width / 2
      let y = camera.size.height * 0.475
      let w = camera.sampleScale * 2.6
      let h = camera.sampleScale * 2.2
      let e = console.edges
      let fallback = [
        CGPoint(x: x - w + e[3], y: y - h + e[0]), CGPoint(x: x + w + e[1], y: y - h + e[0]),
        CGPoint(x: x + w + e[1], y: y + h + e[2]), CGPoint(x: x - w + e[3], y: y + h + e[2]),
      ]
      let points =
        console.room?.space.outline.map { camera.project(World($0.x, camera.centre.y, $0.y)) }
        ?? fallback
      return ZStack {
        Path { p in
          p.addLines(points)
          p.closeSubpath()
        }.stroke(lineWidth: 2).allowsHitTesting(false)
        ForEach(0..<4, id: \.self) { i in
          let a = points[i]
          let b = points[(i + 1) % 4]
          let horizontal = i % 2 == 0
          let sign = i == 0 || i == 3 ? -1.0 : 1.0
          Capsule().frame(width: horizontal ? 32 : 7, height: horizontal ? 7 : 32)
            .shadow(radius: 3).frame(width: 44, height: 44).contentShape(Rectangle())
            .gesture(
              DragGesture().onChanged { value in
                let delta = horizontal ? value.translation.height : value.translation.width
                adjust(i, sign * (delta - offset), camera)
                offset = delta
              }.onEnded { _ in
                offset = 0
                impact(.light)
              }
            )
            .accessibilityElement().accessibilityLabel(
              ["Top edge", "Right edge", "Bottom edge", "Left edge"][i]
            )
            .accessibilityAdjustableAction { direction in
              adjust(i, direction == .increment ? 5 : -5, camera)
            }
            .position(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
        }
      }
    }
    private func adjust(_ i: Int, _ amount: Double, _ c: RoomViewpoint) {
      if console.room != nil {
        console.room?.drag(edge: i, outward: amount / c.sampleScale)
      } else {
        let sign = i == 0 || i == 3 ? -1.0 : 1.0
        console.edges[i] =
          sign * max(-c.size.width * 0.24, min(12, console.edges[i] * sign + amount))
      }
    }

    private var metrics: some View {
      let t = console.display.flow.telemetry
      return Group {
        HStack(spacing: 6) {
          if stage == .scanning || (stage.needsStop && t?.recording == true) {
            Circle().fill(HexStyle.rec).frame(width: 7, height: 7).accessibilityLabel("Recording")
          }
          if stage.needsStop, let height = t?.height, height.isFinite {
            Text("\(height,format:.number.precision(.fractionLength(1))) m")
          } else {
            Text(
              stage == .copy
                ? "USB-C" : stage == .wifi ? "On iPhone" : stage == .scanning ? "Spin" : "Scanned")
          }
          Spacer()
          Text(progress, format: .percent.precision(.fractionLength(0)))
          if stage.needsStop {
            Spacer()
            Image(systemName: "battery.0percent").accessibilityLabel("Battery")
            if let battery = t?.batteryPercent, (0...100).contains(battery) {
              Text("\(Int(battery))%")
            } else {
              Text("—")
            }
          }
        }.font(.counter(.body)).padding(.horizontal, 5).lineLimit(1).minimumScaleFactor(0.6)
        ProgressView(value: progress).tint(HexStyle.ink).accessibilityLabel("Progress")
      }
    }

    @ViewBuilder private var controls: some View {
      if stage.needsStop {
        Button {
          console.stop()
        } label: {
          HStack(spacing: 10) {
            Image(systemName: "stop.fill")
            Text("Stop")
          }.modifier(ActionStyle())
        }.simultaneousGesture(
          DragGesture(minimumDistance: 0).onChanged { _ in
            if stage != .stop && stage != .land {
              console.stop()
              impact(.rigid)
            }
          }
        ).accessibilityIdentifier("drone.stop")
      } else {
        switch stage {
        case .space:
          Toggle(
            "Through doorways",
            isOn: Binding(
              get: { console.room?.throughDoorways ?? fixtureDoorways },
              set: { value in
                fixtureDoorways = value
                console.room?.throughDoorways = value
              })
          )
          .tint(HexStyle.mute).modifier(ActionStyle(solid: false))
          action("Continue")
        case .spin: action("Start scan")
        case .missing: action("Try again")
        case .confirm where console.isFixture:
          Text("Hold").modifier(ActionStyle()).onLongPressGesture(minimumDuration: 1) {
            impact(.medium)
            console.action()
          }.accessibilityAddTraits(.isButton).accessibilityAction { console.action() }
        case .place: action("Place")
        case .ready: slider
        case .swap, .retry:
          if stage == .swap
            && ((console.isFixture && console.display.flow.leg == 0)
              || console.display.checkpoint != nil)
          {
            Button {
              console.swap()
            } label: {
              Text("Swap battery").modifier(ActionStyle(solid: false))
            }
          }
          action("Copy files")
        case .battery: action("Continue")
        case .done:
          Button {
            dismiss()
          } label: {
            Label("Done", systemImage: "checkmark").modifier(ActionStyle())
          }
        default: EmptyView()
        }
      }
    }
    @State private var fixtureDoorways = false
    private func action(_ title: String) -> some View {
      Button {
        impact(.light)
        console.action()
      } label: {
        Text(title).modifier(ActionStyle())
      }
      .disabled(console.busy)
    }
    private func impact(_ style: UIImpactFeedbackGenerator.FeedbackStyle) {
      UIImpactFeedbackGenerator(style: style).impactOccurred()
    }
    private var slider: some View {
      GeometryReader { proxy in
        let travel = max(1, proxy.size.width - 68)
        ZStack(alignment: .leading) {
          Text("Slide to take off").lineLimit(1).minimumScaleFactor(0.6)
            .padding(.leading, 60).frame(maxWidth: .infinity).opacity(sliding > 10 ? 0 : 1)
          Image(systemName: "arrow.right").foregroundStyle(HexStyle.bg).frame(width: 56, height: 56)
            .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: 16))
            .offset(x: min(travel, max(0, sliding)) + 6)
            .gesture(
              DragGesture().updating($sliding) { value, state, _ in state = value.translation.width
              }
              .onEnded { value in
                let fraction = min(1, value.translation.width / travel)
                if fraction >= 0.94 {
                  impact(.medium)
                  console.action(slide: fraction)
                }
              })
        }.font(.instrument(.label, strong: true)).frame(height: 68).background(
          HexStyle.up, in: RoundedRectangle(cornerRadius: 20)
        )
        .overlay(
          RoundedRectangle(cornerRadius: 20).strokeBorder(HexStyle.line).allowsHitTesting(false))
      }.frame(height: 68).disabled(!console.canSlide || console.busy).opacity(
        console.canSlide ? 1 : 0.55
      )
      .accessibilityElement(children: .ignore).accessibilityLabel("Take off")
      .accessibilityAddTraits(.isButton)
      .accessibilityAction { console.action() }
    }

    private struct ActionStyle: ViewModifier {
      var solid = true
      func body(content: Content) -> some View {
        content.font(.instrument(.label, strong: true)).padding(.horizontal, 20).frame(
          maxWidth: .infinity, minHeight: 60
        )
        .foregroundStyle(solid ? HexStyle.bg : HexStyle.ink)
        .background(
          solid ? HexStyle.ink : HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.large)
        )
        .overlay(
          RoundedRectangle(cornerRadius: HexStyle.large).strokeBorder(
            solid ? .clear : HexStyle.line
          )
          .allowsHitTesting(false))
      }
    }
  }

  private struct DroneIllustration: View {
    var pulse: Double
    var body: some View {
      Canvas { context, size in
        context.scaleBy(x: size.width / 280, y: size.height / 300)
        let shade = GraphicsContext.Shading.linearGradient(
          Gradient(colors: [.white, .gray]), startPoint: .zero, endPoint: CGPoint(x: 80, y: 280))
        for x in [74.0, 206.0] {
          for y in [84.0, 216.0] {
            let circle = Path(ellipseIn: CGRect(x: x - 62, y: y - 62, width: 124, height: 124))
            context.fill(circle, with: .color(.black.opacity(0.7)))
            context.stroke(circle, with: shade, lineWidth: 6)
            var local = context
            local.translateBy(x: x, y: y)
            local.rotate(by: .degrees(x == 74 ? (y == 84 ? -28 : 60) : (y == 84 ? 45 : -50)))
            local.fill(
              Path(roundedRect: CGRect(x: -54, y: -7, width: 108, height: 14), cornerRadius: 6),
              with: shade)
            local.fill(
              Path(ellipseIn: CGRect(x: -8, y: -8, width: 16, height: 16)), with: .color(.gray))
          }
        }
        context.fill(
          Path(roundedRect: CGRect(x: 110, y: 20, width: 60, height: 236), cornerRadius: 26),
          with: .color(.black))
        context.fill(
          Path(roundedRect: CGRect(x: 101, y: 51, width: 78, height: 217), cornerRadius: 26),
          with: shade)
        context.fill(
          Path(roundedRect: CGRect(x: 112, y: 115, width: 56, height: 132), cornerRadius: 15),
          with: shade)
        for i in [84.0, 90.0, 96.0] {
          context.fill(Path(CGRect(x: 120, y: i, width: 40, height: 2)), with: .color(.gray))
        }
        context.fill(
          Path(ellipseIn: CGRect(x: 129, y: 199, width: 22, height: 22)),
          with: .color(.black.opacity(0.6)))
        if pulse > 0 {
          let r = 21 * pulse
          context.stroke(
            Path(ellipseIn: CGRect(x: 140 - r, y: 210 - r, width: 2 * r, height: 2 * r)),
            with: .color(.white), lineWidth: 3)
        }
      }.aspectRatio(280.0 / 300, contentMode: .fit).rotationEffect(.degrees(-12))
        .rotation3DEffect(.degrees(22), axis: (1, 0, 0)).shadow(radius: 20, y: 24)
        .accessibilityHidden(true)
    }
  }
#endif
