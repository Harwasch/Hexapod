#if os(iOS) && canImport(SwiftUI)
  import Accessibility
  import DroneKit
  import SwiftUI
  import UniformTypeIdentifiers

  struct DroneScreen: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduced
    @State private var console: DroneConsole
    @State private var offset: Double = 0
    @State private var orbit = World(0, 0, 1)
    @State private var release = -10.0
    @State private var touching = false
    @State private var baseline = World(0, 0, 1)
    @State private var entered = 0.0
    @State private var previous: AircraftImage?
    @State private var launchPoint: World?
    @State private var lastCentre: World?
    @State private var preview: RecoveryPreview?
    @State private var previewCharge = 84.0
    @State private var boxOffset = 0.0
    @State private var previewStage: DroneStage?
    @State private var selected = 0
    private var stage: DroneStage { previewStage ?? console.stage }
    private var title: String { preview?.rawValue ?? previewStage?.rawValue ?? console.title }
    private var moving: Double { reduced ? 0 : console.tick / 1.2 }
    private var elapsed: Double { max(0, console.tick - entered) }
    private var adjustment: World {
      if touching { return orbit }
      let factor = reduced ? 0 : exp(-max(0, console.tick - release - 0.65) / 0.36)
      return World(0, 0, 1) + (orbit - World(0, 0, 1)) * factor
    }
    private var home: World? {
      launchPoint ?? (console.isFixture ? World(0.48, 0, 1.55) : nil)
    }
    private func image(_ stage: DroneStage, time: Double) -> AircraftImage? {
      if console.isFixture, let home {
        if preview == .blocked {
          return AircraftImage(point: World(home.x, 0.85, home.z), bearing: 0.95)
        }
        if preview?.offline == true { return .demo(.explore, time: 3.3, home: home, from: nil) }
        return .demo(stage, time: time, home: home, from: previous)
      }
      guard let body = console.display.body else { return nil }
      let ray = body.rotateRay(World(0, 0, -1))
      return AircraftImage(point: body.position, bearing: atan2(-ray.x, -ray.z))
    }
    private var aircraft: AircraftImage? { image(stage, time: elapsed) }
    private var coverage: Double {
      let value = console.display.progress.coverage
      if !console.isFixture { return value }
      if previewStage != nil { return 0.35 }
      if console.display.flow.leg > 0 { return value }
      // The rehearsal starts exploration at 0.22. Map that interval to 0...63%.
      return max(0, (value - 0.22) / 0.41 * 0.63)
    }
    private var progress: Double {
      switch stage {
      case .scanning, .copy: console.fraction
      case .wifi: 1
      default: coverage
      }
    }
    init(console: DroneConsole) {
      _console = State(initialValue: console)
      #if DEBUG
        if console.isFixture {
          let args = ProcessInfo.processInfo.arguments
          let preview: RecoveryPreview? =
            args.contains("--drone-blocked")
            ? .blocked
            : args.contains("--drone-unknown")
              ? .unknown : args.contains("--drone-reconnect") ? .reconnect : nil
          _previewCharge = State(initialValue: preview == .blocked ? 16 : 84)
          _preview = State(initialValue: preview)
          _previewStage = State(initialValue: preview == nil ? nil : .lock)
        }
      #endif
    }

    var body: some View {
      @Bindable var state = console
      GeometryReader { proxy in
        let size = proxy.size
        let small = size.height < 730
        let camera = viewpoint(size)
        ZStack {
          RadialGradient(
            colors: [HexStyle.up, HexStyle.bg], center: .center,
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
          if console.desk != nil {
            PlanEditor(
              console: console, selected: $selected, floor: console.room?.floor ?? 0,
              camera: camera)
          } else if stage == .space {
            outline(camera)
          }
          if stage == .ready, let area = console.display.area?.draft {
            AreaArtwork(
              scan: area.scan.map(\.proposal), avoid: area.avoid.map(\.proposal),
              mayFly: area.mayFly.map(\.proposal), floor: console.room?.floor ?? 0,
              camera: camera, pins: false)
          }
          if stage.step == 4 {
            flightFade
            if let aircraft {
              FlightArtwork(
                camera: camera, aircraft: aircraft, floor: console.room?.floor ?? 0, home: home,
                stage: stage, preview: preview, phase: moving, boxOffset: boxOffset)
              if preview == .blocked {
                let p = camera.project(World(aircraft.point.x, 0, aircraft.point.z))
                Color.clear.frame(width: 64, height: 64).contentShape(Rectangle())
                  .gesture(
                    DragGesture(coordinateSpace: .global).onChanged { value in
                      boxOffset = value.translation.width
                    }.onEnded { _ in
                      if abs(boxOffset) > 54 { previewLand() }
                      boxOffset = 0
                    }
                  )
                  .accessibilityElement().accessibilityLabel("Move box")
                  .accessibilityAction { previewLand() }
                  .position(x: p.x + boxOffset, y: p.y - 12)
              }
            }
          }
          if stage.needsStop && stage != .launch && preview?.offline != true
            && console.display.offer == nil && console.display.clear == nil && preview != .blocked
          {
            feed(size, small)
          }
          MissionHeading(title: title, step: stage.step, compact: small && stage == .explore)
            .padding(.horizontal, 20).padding(.top, size.height * (small ? 0.13 : 0.15))
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
          HStack {
            if console.desk != nil {
              Button {
                selected = 0
                console.planBack()
              } label: {
                RoundIcon(symbol: "chevron.left")
              }.accessibilityLabel("Back")
            } else if !stage.needsStop && stage != .copy && stage != .done
              && !(console.isFixture && stage.step == 5)
            {
              Button {
                console.exit()
                dismiss()
              } label: {
                RoundIcon(symbol: "xmark")
              }
              .accessibilityLabel("Close").disabled(console.busy)
            }
            Spacer()
            if console.simulated {
              SimulatedTag()
            }
          }.frame(height: 44).padding(.horizontal, 20)
            .padding(.top, max(proxy.safeAreaInsets.top, size.height * (small ? 0.04 : 0.065)))
            .frame(maxHeight: .infinity, alignment: .top)
          if let receipt = console.receipt {
            Text(receipt).font(.instrument(.body)).padding(12).cameraGlass()
              .position(x: size.width / 2, y: size.height * 0.3).allowsHitTesting(false)
          }
          VStack(spacing: small ? 10 : 14) {
            if stage.needsStop {
              VStack(spacing: 0) {
                // Before a question: that one ends with the landing anyway.
                if let question = console.display.clear {
                  ClearToLand(small: small) {
                    impact(.medium)
                    console.clearToLand(question)
                  } wait: {
                    impact(.light)
                    console.waitToLand(question)
                  }
                } else if preview == .blocked {
                  ClearToLand(small: small) { previewLand() } wait: {}
                } else if console.display.line == .below {
                  KeepBelowClear(small: small)
                } else if let offer = console.display.offer, console.desk == nil {
                  LiveQuestion(console: console, offer: offer, small: small).id(offer.question.id)
                    .transition(reduced ? .identity : .opacity.animation(.easeOut(duration: 0.24)))
                } else if let door = console.display.door {
                  Label(door.text, systemImage: door.fits ? "clock" : "door.left.hand.open")
                    .font(.instrument(.label, strong: true)).lineLimit(1).minimumScaleFactor(0.7)
                    .padding(.horizontal, 18).frame(minHeight: 44).cameraGlass()
                    .transition(.opacity).allowsHitTesting(false)
                    .accessibilityIdentifier("drone.door")
                } else if let notice = console.display.line {
                  Text(notice.rawValue).font(.instrument(.label, strong: true)).lineLimit(1)
                    .minimumScaleFactor(0.7).padding(.horizontal, 18).frame(minHeight: 44)
                    .cameraGlass().accessibilityIdentifier("drone.notice")
                }
                if (stage != .launch && preview?.offline != true) || console.display.offer != nil {
                  FlightReadout(small: small) {
                    if stage != .launch && preview?.offline != true { metrics }
                  }
                }
                controls
              }
            } else if [.scanning, .copy, .wifi, .swap].contains(stage) {
              metrics
            }
            if !stage.needsStop && console.desk != nil {
              PlanControls(
                console: console, selected: $selected, floor: console.room?.floor ?? 0, small: small
              )
            } else if !stage.needsStop {
              controls
            }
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
      .onChange(of: console.display.body?.position) { _, point in
        if stage.step == 4, let point { lastCentre = point }
      }
      .onChange(of: stage) { old, value in
        if value.step != 4 { lastCentre = nil }
        if previewStage == nil { previous = image(old, time: elapsed) }
        entered = console.tick
        if value == .ready, let p = console.display.body?.position {
          launchPoint = World(p.x, console.room?.floor ?? 0, p.z)
        }
        // Under the question the title stays, and its name must not cut the question off.
        if UIAccessibility.isVoiceOverRunning && console.display.clear == nil {
          UIAccessibility.post(notification: .announcement, argument: title)
        }
      }
      .onChange(of: console.display.notice) { _, value in
        guard let value, value == .below else { return }
        impact(.heavy)
        // The stage changes at the same moment, and its name must not cut this off.
        var words = AttributedString(value.rawValue)
        words.accessibilitySpeechAnnouncementPriority = .high
        AccessibilityNotification.Announcement(words).post()
      }
      .onChange(of: console.display.clear) { _, value in
        guard let value, value.first else { return }
        impact(.heavy)
        var words = AttributedString(ClearToLand.question)
        words.accessibilitySpeechAnnouncementPriority = .high
        AccessibilityNotification.Announcement(words).post()
      }
      .onChange(of: console.display.door) { _, value in
        guard let value, !value.fits else { return }
        impact(.soft)
        UIAccessibility.post(notification: .announcement, argument: value.text)
      }
      .onChange(of: console.tick) { _, _ in
        guard let previewStage else { return }
        if preview == .reconnect && elapsed >= 3 {
          previous = aircraft
          preview = nil
          self.previewStage = .stop
        } else if previewStage == .stop && elapsed >= 1.4 {
          previewLand()
        } else if previewStage == .land && elapsed >= 2.1 {
          dismiss()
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

    private var flightFade: some View {
      LinearGradient(
        stops: [
          .init(color: HexStyle.bg.opacity(0.94), location: 0),
          .init(color: HexStyle.bg.opacity(0.58), location: 0.24),
          .init(color: HexStyle.bg.opacity(0.08), location: 0.42),
          .init(color: HexStyle.bg.opacity(0.13), location: 0.60),
          .init(color: HexStyle.bg.opacity(0.84), location: 0.83),
          .init(color: HexStyle.bg.opacity(0.98), location: 1),
        ], startPoint: .top, endPoint: .bottom
      ).allowsHitTesting(false)
    }
    private func viewpoint(_ size: CGSize) -> RoomViewpoint {
      let map = stage == .space || console.desk != nil
      let w = size.width
      let h = size.height
      let room = console.room
      let floor = room?.floor ?? 0
      var width = 5.2
      var depth = 4.4
      var centre = World(0, 1.15, 0)
      var axis = 0.0
      if let room {
        let p = room.space.outline
        centre = World((p[0].x + p[2].x) / 2, room.floor + 1.15, (p[0].y + p[2].y) / 2)
        width = room.limits[1] + room.limits[3]
        depth = room.limits[0] + room.limits[2]
        axis = -atan2(room.east.y, room.east.x)
      }
      if map {
        centre.y = floor
        let scale = min((w - 44) / width, h * (h < 730 ? 0.372 : 0.43) / depth)
        return RoomViewpoint(
          size: size, centre: centre, sampleScale: scale, yaw: axis, overhead: true,
          fraction: 1, anchor: PlanPoint(0.5, h < 730 ? 0.465 : 0.475))
      }
      let fill = console.isFixture && stage != .done ? 0.58 + 0.42 * coverage : 1
      let hand = adjustment
      if stage.step == 4 {
        // Keep the room framed on loss of pose, but draw only a known aircraft.
        let focus = aircraft?.point ?? lastCentre ?? centre
        let follow = min(1, max(0, (focus.y - floor) / 1.32))
        let returning = stage == .low || stage == .home
        let dx = (home?.x ?? focus.x) - focus.x
        let dz = (home?.z ?? focus.z) - focus.z
        let pullback = min(1, elapsed * 5 / 1.8)
        let distance = returning ? hypot(dx, dz) * pullback : 0
        let yaw = hand.x + 0.86 + 0.07 * sin(moving * 0.24) - 0.12 * (focus.z - centre.z)
        let tilt = min(1.4, max(0.32, hand.y + 1.04 - 0.36 * follow))
        let scale = hand.z * h * (0.31 - 0.108 * follow - min(0.06, distance * 0.03))
        let shift = returning ? dz * sin(yaw) * scale * 0.47 * pullback / w : 0
        let x = preview == .blocked ? 0.34 : 0.5 - 0.065 * follow + shift
        let y = preview == .blocked ? 0.39 : 0.51 - 0.052 * follow - min(0.065, distance * 0.06)
        let lift = console.display.offer == nil && console.display.clear == nil ? 0 : (h < 730 ? 0.18 : 0.104)
        return RoomViewpoint(
          size: size, centre: focus, sampleScale: scale, yaw: yaw,
          overhead: false, fraction: fill, pitch: tilt, anchor: PlanPoint(x, y - lift))
      }
      let drift = stage == .done && !reduced ? 0.58 * sin(elapsed / 5.8) : 0.07 * sin(moving * 0.36)
      let yaw = hand.x + (stage == .done ? 0.74 : console.heading) + drift
      let span = width * abs(cos(yaw - axis)) + depth * abs(sin(yaw - axis))
      let scale = hand.z * min((w - 24) / span, h * 0.38 / 6)
      return RoomViewpoint(
        size: size, centre: centre, sampleScale: scale, yaw: yaw, overhead: false,
        fraction: fill, pitch: min(1.4, max(0.32, hand.y + 0.65)),
        anchor: PlanPoint(0.5, stage == .swap ? 0.445 : 0.485))
    }

    private var inspection: some Gesture {
      DragGesture().simultaneously(with: MagnifyGesture()).onChanged { value in
        if !touching {
          baseline = adjustment
          touching = true
        }
        let translation = value.first?.translation ?? .zero
        let zoom = value.second?.magnification ?? 1
        orbit = World(
          baseline.x + translation.width * 0.009, baseline.y + translation.height * 0.004,
          max(0.64, min(2, baseline.z * zoom)))
      }.onEnded { _ in
        touching = false
        release = console.tick
      }
    }
    @ViewBuilder private func scene(_ c: RoomViewpoint) -> some View {
      let size = c.size
      if stage.step == 3 && stage != .place {
        PairingArtwork(size: size, stage: stage, phase: moving, elapsed: elapsed)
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
          .shadow(color: stage == .done ? .black.opacity(0.73) : .clear, radius: 20, y: 20)
          .saturation(
            preview?.offline == true ? 0 : stage == .lost ? 0.25 : stage == .stop ? 0.5 : 1
          )
          .colorMultiply(Color(white: preview?.offline == true ? 0.5 : stage == .lost ? 0.72 : 1))
          .mask {
            if c.overhead { outlinePath(c) } else { Rectangle() }
          }
          .contentShape(Rectangle())
          .gesture(inspection, including: c.overhead ? .none : .all)
          .accessibilityElement().accessibilityLabel("Three dimensional scan")
        if stage == .done || stage == .battery {
          RoundIcon(symbol: stage == .done ? "checkmark" : "battery.25percent")
            .position(x: size.width / 2, y: size.height * 0.744).accessibilityHidden(true)
        }
      }
    }

    @ViewBuilder private func feed(_ size: CGSize, _ small: Bool) -> some View {
      let width: Double = small ? (preview == .blocked ? 96 : 112) : 144
      let target = CGSize(width: width, height: width * 2 / 3)
      if console.isFixture || console.display.picture?.rgb != nil {
        ZStack(alignment: .topLeading) {
          if console.isFixture {
            DroneDollhouse(
              points: console.points, revision: console.revision,
              camera: RoomViewpoint(
                size: target, sampleScale: width * 0.625, yaw: aircraft?.bearing ?? 0.95,
                overhead: false, fraction: 1,
                eye: aircraft?.point, pitch: 0.26))
          } else if let frame = console.display.picture?.cgImage {
            Image(decorative: frame, scale: 1).resizable().scaledToFill().frame(
              width: width, height: target.height)
          }
          LiveBadge().padding(6)
        }.frame(width: width, height: target.height).background(HexStyle.up)
          .clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
          .overlay(
            RoundedRectangle(cornerRadius: HexStyle.small).strokeBorder(.white.opacity(0.25))
          )
          .padding(.trailing, 20).padding(
            .bottom,
            size.height * (preview == .blocked ? (small ? 0.40 : 0.36) : small ? 0.29 : 0.27)
          )
          .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing)
          .accessibilityLabel("Live drone camera")
      }
    }

    private func corners(_ camera: RoomViewpoint) -> [CGPoint] {
      let x = camera.size.width / 2
      let y = camera.originY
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
      return points
    }
    private func outlinePath(_ camera: RoomViewpoint) -> Path {
      Path { p in
        p.addLines(corners(camera))
        p.closeSubpath()
      }
    }
    private func outline(_ camera: RoomViewpoint) -> some View {
      let points = corners(camera)
      return ZStack {
        Path { p in
          p.addLines(points)
          p.closeSubpath()
        }.stroke(lineWidth: 2).allowsHitTesting(false)
        if let home {
          Text("H").font(.instrument(.label)).frame(width: 32, height: 32)
            .background(.black.opacity(0.65), in: Circle()).overlay(Circle().stroke(lineWidth: 2))
            .position(camera.project(home)).allowsHitTesting(false).accessibilityLabel(
              "Launch spot")
        }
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

    private var charge: Double? {
      guard console.isFixture else { return console.display.flow.telemetry?.batteryPercent }
      if previewStage != nil { return previewCharge }
      let second = console.display.flow.leg > 0
      let fraction = second ? (coverage - 0.63) / 0.37 : coverage / 0.63
      return (84 - (second ? 44 : 68) * fraction).rounded()
    }
    private var metrics: some View {
      let t = console.display.flow.telemetry
      return Group {
        HStack(spacing: 6) {
          if stage == .scanning
            || (console.isFixture ? stage == .explore : stage.needsStop && t?.recording == true)
          {
            Circle().fill(HexStyle.rec).frame(width: 7, height: 7).accessibilityLabel("Recording")
          }
          if stage.needsStop, let height = console.isFixture ? aircraft?.point.y : t?.height,
            height.isFinite
          {
            Text("\(height,format:.number.precision(.fractionLength(1))) m")
          } else {
            Text(
              stage == .copy
                ? "USB-C" : stage == .wifi ? "On iPhone" : stage == .scanning ? "Spin" : "Scanned")
          }
          Spacer()
          if stage == .copy || stage == .swap || (stage.needsStop && progress > 0) {
            Text(progress, format: .percent.precision(.fractionLength(0)))
          }
          if stage.needsStop {
            Spacer()
            let low = (charge ?? 100) <= 20
            Image(
              systemName: low
                ? "battery.25percent"
                : (charge ?? 100) > 60 ? "battery.75percent" : "battery.50percent"
            )
            .foregroundStyle(low ? HexStyle.caution : HexStyle.ink)
            .accessibilityLabel("Battery")
            if let battery = charge, (0...100).contains(battery) {
              Text("\(Int(battery))%").foregroundStyle(low ? HexStyle.caution : HexStyle.ink)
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
        if previewStage == nil && !console.isFixture {
          if console.display.asksEmpty { nobody }
          if stage == .reconnecting || stage == .unresolved {
            Button {
              impact(.medium)
              console.confirmGround()
            } label: {
              Text("It’s on the ground")
            }.buttonStyle(MissionButton(primary: false)).padding(.bottom, 75)
              .accessibilityIdentifier("drone.onGround")
          }
        }
        if preview == .unknown {
          Button {
            preview = .reconnect
            entered = console.tick
          } label: {
            Text("Reconnect")
          }.buttonStyle(MissionButton(primary: false)).padding(.bottom, 75)
        }
        Button {
          if previewStage == nil {
            console.stop()
          } else if preview == .unknown {
            preview = .reconnect
            entered = console.tick
          }
        } label: {
          FlightStopLabel()
        }.simultaneousGesture(
          DragGesture(minimumDistance: 0).onChanged { _ in
            if previewStage == nil && stage != .stop && stage != .land {
              console.stop()
              impact(.rigid)
            }
          }
        ).accessibilityIdentifier("drone.stop")
      } else {
        switch stage {
        case .space:
          action("Continue")
        case .spin: action("Start scan")
        case .missing: action("Try again")
        case .confirm where console.isFixture:
          Text("Hold").panelAction().onLongPressGesture(minimumDuration: 1) {
            impact(.medium)
            console.action()
          }.accessibilityAddTraits(.isButton).accessibilityAction { console.action() }
        case .place: action("Place")
        case .ready:
          if !console.unproven.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
              Text("Missing").foregroundStyle(HexStyle.mute)
              Text(console.unproven.joined(separator: " · ")).lineLimit(4).minimumScaleFactor(0.7)
            }.font(.instrument(.body)).frame(maxWidth: .infinity, alignment: .leading)
              .accessibilityElement(children: .combine).accessibilityIdentifier("drone.unproven")
          }
          if let limit = console.display.area?.draft.heightLimit {
            Text(
              "\(limit - (console.room?.floor ?? 0), format: .number.precision(.fractionLength(1))) m max"
            ).font(.counter(.body))
          }
          if console.display.asksEmpty { nobody } else { slider }
        case .swap where console.display.flow.recovered:
          // Nothing of that flight is left on this phone to match files with. A new one starts at
          // the camera, with its place.
          Button {
            console.exit()
            dismiss()
          } label: {
            Label("Done", systemImage: "checkmark").panelAction()
          }
        case .swap, .retry:
          if stage == .swap && !console.display.missing.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
              Text("Missing").foregroundStyle(HexStyle.mute)
              Text(console.display.missing.joined(separator: " · ")).font(.instrument(.title))
            }.font(.instrument(.body)).frame(maxWidth: .infinity, alignment: .leading)
          }
          if stage == .swap && !console.display.leftOver.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
              Text("Left over").foregroundStyle(HexStyle.mute)
              ForEach(console.display.leftOver.indices, id: \.self) { i in
                let place = console.display.leftOver[i]
                Label(
                  place.name, systemImage: place.kind == .door ? "door.left.hand.open" : "mappin"
                ).font(.instrument(.title))
              }
            }.font(.instrument(.body)).frame(maxWidth: .infinity, alignment: .leading)
              .accessibilityElement(children: .combine).accessibilityIdentifier("drone.leftOver")
          }
          if stage == .swap && !console.display.closed.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
              Text("Not reachable").foregroundStyle(HexStyle.mute)
              Text(console.display.closed.joined(separator: " · ")).lineLimit(2)
            }.font(.instrument(.body)).frame(maxWidth: .infinity, alignment: .leading)
          }
          if stage == .swap
            && ((console.isFixture && console.display.flow.leg == 0)
              || (console.display.checkpoint != nil && !console.display.missing.isEmpty))
          {
            Button {
              console.swap()
            } label: {
              Text("Swap battery")
            }.buttonStyle(MissionButton(primary: false))
          }
          action("Copy files")
        case .battery: action("Continue")
        case .done:
          Button {
            dismiss()
          } label: {
            Label("Done", systemImage: "checkmark").panelAction()
          }
        default: EmptyView()
        }
      }
    }
    private func previewLand() {
      previous = aircraft
      preview = nil
      previewStage = .land
      entered = console.tick
    }
    private func action(_ title: String) -> some View {
      Button {
        impact(.light)
        console.action()
      } label: {
        Text(title).panelAction()
      }
      .disabled(console.busy)
    }
    private func impact(_ style: UIImpactFeedbackGenerator.FeedbackStyle) {
      UIImpactFeedbackGenerator(style: style).impactOccurred()
    }
    private var nobody: some View {
      Button {
        impact(.medium)
        console.roomIsEmpty()
      } label: {
        Text("Nobody in here").panelAction()
      }.disabled(console.busy).accessibilityIdentifier("drone.empty")
    }
    private var slider: some View {
      // The outline of this very drawing goes with the slide, not whatever is newest by then.
      let shown = console.display.area
      return TakeoffSlider(
        slide: { fraction in
          impact(.medium)
          console.action(slide: fraction, shown: shown)
        }, activate: { console.action(shown: shown) }
      ).disabled(!console.canSlide || console.busy).opacity(console.canSlide ? 1 : 0.55)
    }
  }

  /// For whoever stands near the drone, not only for the one holding the phone: big enough to read
  /// from a few metres, and never in the way of a press.
  struct KeepBelowClear: View {
    let small: Bool
    var body: some View {
      Text(FlightNotice.below.rawValue)
        .font(.custom("InstrumentSans-SemiBold", fixedSize: small ? 44 : 56))
        .lineLimit(2).minimumScaleFactor(0.6).multilineTextAlignment(.center)
        .foregroundStyle(HexStyle.bg).padding(.horizontal, 18).padding(.vertical, small ? 8 : 12)
        .frame(maxWidth: .infinity)
        .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.large))
        .padding(.bottom, small ? 6 : 10)
        .allowsHitTesting(false).accessibilityIdentifier("drone.notice")
    }
  }

  /// Asked of whoever stands by the drone, so it reads from a few metres like "Keep below clear".
  struct ClearToLand: View {
    static let question = "Clear to land?"
    let small: Bool
    let clear: () -> Void
    let wait: () -> Void
    var body: some View {
      VStack(spacing: small ? 8 : 14) {
        Text(Self.question)
          .font(.custom("InstrumentSans-SemiBold", fixedSize: small ? 42 : 52))
          .lineLimit(1).minimumScaleFactor(0.6).accessibilityIdentifier("drone.clear")
        HStack(spacing: 10) {
          Button(action: clear) {
            label("Clear").foregroundStyle(HexStyle.bg).frame(maxWidth: .infinity)
              .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.small))
          }.accessibilityIdentifier("drone.clear.yes")
          Button(action: wait) {
            label("Wait").frame(width: small ? 96 : 116)
              .background(HexStyle.line, in: RoundedRectangle(cornerRadius: HexStyle.small))
          }.accessibilityIdentifier("drone.clear.wait")
        }
      }.foregroundStyle(HexStyle.ink).padding(small ? 10 : 14).frame(maxWidth: .infinity)
        .background(HexStyle.up.opacity(0.96), in: RoundedRectangle(cornerRadius: HexStyle.large))
        .overlay(
          RoundedRectangle(cornerRadius: HexStyle.large).strokeBorder(HexStyle.ink.opacity(0.14)))
        .padding(.bottom, small ? 6 : 10)
    }
    private func label(_ text: String) -> some View {
      Text(text).font(.custom("InstrumentSans-SemiBold", fixedSize: small ? 24 : 30)).lineLimit(1)
        .frame(minHeight: small ? 60 : 76)
    }
  }

  struct TakeoffSlider: View {
    let slide: (Double) -> Void
    let activate: () -> Void
    @GestureState private var sliding: Double = 0

    var body: some View {
      GeometryReader { proxy in
        let travel = max(1, proxy.size.width - 68)
        ZStack(alignment: .leading) {
          Text("Slide to take off").lineLimit(1).minimumScaleFactor(0.6)
            .padding(.leading, 60).frame(maxWidth: .infinity).opacity(sliding > 10 ? 0 : 1)
          Image(systemName: "arrow.right").foregroundStyle(HexStyle.ink).frame(
            width: 56, height: 56
          )
          .background(HexStyle.line, in: RoundedRectangle(cornerRadius: HexStyle.small))
          .offset(x: min(travel, max(0, sliding)) + 6)
          .gesture(
            DragGesture().updating($sliding) { value, state, _ in state = value.translation.width
            }
            .onEnded { value in
              let fraction = min(1, value.translation.width / travel)
              if fraction >= 0.94 {
                slide(fraction)
              }
            })
        }.font(.instrument(.label, strong: true)).frame(height: 68).background(
          HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.large)
        )
        .overlay(
          RoundedRectangle(cornerRadius: HexStyle.large).strokeBorder(HexStyle.line)
            .allowsHitTesting(false))
      }.frame(height: 68)
        .accessibilityElement(children: .ignore).accessibilityLabel("Take off")
        .accessibilityAddTraits(.isButton)
        .accessibilityAction { activate() }
    }
  }

  struct PairingArtwork: View {
    let size: CGSize
    let stage: DroneStage
    let phase: Double
    var elapsed = 0.0
    @Environment(\.accessibilityReduceMotion) private var reduced

    var body: some View {
      ZStack {
        if stage != .missing {
          ForEach(0..<3, id: \.self) { i in
            let t = (phase * 0.55 + Double(i) / 3).truncatingRemainder(dividingBy: 1)
            Circle().stroke(HexStyle.mute.opacity(0.4 * (1 - t)))
              .frame(width: size.width * (0.58 + 0.76 * t))
          }
        }
        if stage == .joining {
          ScanArc(fraction: elapsed / 1.7, diameter: size.width * 0.84)
        }
        DroneIllustration(
          pulse: stage == .confirm ? (reduced ? 1 : 1 + 0.35 * cos(phase * 4.2)) : 0
        ).frame(width: min(size.width * 0.63, size.height * 0.30))
      }.accessibilityHidden(true)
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
