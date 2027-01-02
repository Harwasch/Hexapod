#if os(iOS) && canImport(SwiftUI)
  import Accessibility
  import DroneKit
  import SwiftUI
  import UniformTypeIdentifiers

  struct DroneScreen: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduced
    @Environment(\.dynamicTypeSize) private var type
    @State private var following = true
    @State private var console: DroneConsole
    @State private var offset: Double = 0
    @State private var orbit = World(0, 0, 1)
    @State private var release = -10.0
    @State private var touching = false
    @State private var baseline = World(0, 0, 1)
    @State private var entered = 0.0
    @State private var pausedAt = 0.0
    @State private var pausedStage: DroneStage?
    @State private var pausedFrom: AircraftImage?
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
      if touching || stage.step == 4 { return orbit }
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
    private var position: FlightPosition {
      FlightPosition(
        stage: preview?.offline == true ? .reconnecting : stage, point: aircraft?.point,
        previous: lastCentre, ahead: console.display.ahead)
    }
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
          if preview?.offline == true {
            let point = AircraftImage.demo(.explore, time: 3.3, home: World(0.48, 0, 1.55), from: nil).point
            _lastCentre = State(initialValue: point)
          }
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
        let layout = FlightLayout(size: size, stage: stage, card: flightCard,
          largeText: type >= .xxLarge, bottomInset: proxy.safeAreaInsets.bottom)
        let camera = viewpoint(layout)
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
          if !stage.needsStop && console.desk != nil {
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
            flight(layout, camera).dynamicTypeSize(...DynamicTypeSize.xxxLarge)
          }
          if !stage.needsStop {
            MissionHeading(title: title, step: stage.step)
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
                .accessibilityLabel("Close").disabled(console.busy && stage != .ready)
              }
              Spacer()
              if console.simulated {
                SimulatedTag()
              }
            }.frame(height: 44).padding(.horizontal, 20)
              .padding(.top, max(proxy.safeAreaInsets.top, size.height * (small ? 0.04 : 0.065)))
              .frame(maxHeight: .infinity, alignment: .top)
            VStack(spacing: small ? 10 : 14) {
              if [.scanning, .copy, .wifi, .swap].contains(stage) {
                metrics
              }
              if console.desk != nil {
                PlanControls(
                  console: console, selected: $selected, floor: console.room?.floor ?? 0, small: small
                )
              } else {
                controls
              }
            }.padding(.horizontal, 20).padding(
              .bottom, max(proxy.safeAreaInsets.bottom, size.height * (small ? 0.04 : 0.056))
            )
            .frame(maxHeight: .infinity, alignment: .bottom)
          }
        }.frame(width: size.width, height: size.height).clipped()
          .onChange(of: size, initial: true) { _, value in console.viewport = value }
      }
      .ignoresSafeArea().foregroundStyle(HexStyle.ink).buttonStyle(.plain)
      .preferredColorScheme(.dark).statusBarHidden().interactiveDismissDisabled(stage.needsStop)
      .keepScreenAwake(stage != .done && stage != .wifi)
      .onChange(of: phase) { _, value in if value == .background { console.stop(background: true) }
      }
      .onChange(of: position.live, initial: true) { _, point in
        if stage.step == 4, let point { lastCentre = point }
      }
      .onChange(of: stage) { old, value in
        if value.step != 4 { lastCentre = nil }
        if value == .ready {
          following = true
          orbit = World(0, 0, 1)
        }
        if console.isFixture && previewStage == nil {
          if value == .paused {
            pausedStage = old
            pausedFrom = previous
            pausedAt = elapsed
          }
          if old == .paused && value == pausedStage {
            previous = pausedFrom
            entered = console.tick - pausedAt
          } else {
            previous = image(old, time: elapsed)
            entered = console.tick
          }
        } else {
          entered = console.tick
        }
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

    private var flightCard: FlightCard {
      if console.display.clear != nil || preview == .blocked { return .clear }
      if preview == .unknown || (!console.isFixture && (stage == .reconnecting || stage == .unresolved)) {
        return .recovery
      }
      if console.display.line == .below { return .notice }
      if console.display.offer != nil && console.desk == nil { return .offer }
      if console.display.door != nil { return .door }
      if console.display.line != nil { return .notice }
      if console.error { return .error }
      if console.receipt != nil { return .receipt }
      return .none
    }

    @ViewBuilder private func flight(_ layout: FlightLayout, _ camera: RoomViewpoint) -> some View {
      let floor = console.room?.floor ?? 0
      let ahead = position.ahead
      FlightFade()
      if layout.card == .offer, let target = console.display.offer?.question.target.area {
        AskedArea(
          outline: target.outline.map { camera.project(World($0.x, target.floor ?? floor, $0.y)) },
          name: target.name, layout: layout)
      }
      if position.lost {
        if let last = position.lastSeen { LastSeen(point: camera.project(last)) }
      } else if let aircraft {
        FlightArtwork(
          camera: camera, aircraft: aircraft, floor: floor, ahead: ahead,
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
      if stage.needsStop {
        let flow = console.display.flow
        let heading = FlightHeading(layout: layout, title: title, simulated: console.simulated,
          altitude: position.lost ? nil : (console.isFixture ? aircraft?.point.y : flow.telemetry?.height),
          battery: charge, ahead: ahead, recording: flow.telemetry?.recording == true)
        FlightControls(
          layout: layout, following: $following, paused: flow.paused && stage == .paused,
          mayPause: flow.mayPause, mayComeHome: flow.mayComeHome,
          togglePause: console.togglePause, comeHome: console.comeHome,
          stop: {
            if previewStage == nil { console.stop() }
            else if preview == .unknown {
              preview = .reconnect
              entered = console.tick
            }
          },
          touchStop: {
            if previewStage == nil && stage != .stop && stage != .land {
              console.stop()
              impact(.rigid)
            }
          },
          heading: heading,
          hasCamera: !position.lost && (console.isFixture || console.display.picture?.rgb != nil),
          feed: { feed($0) },
          card: { prompt(layout) })
      }
    }

    @ViewBuilder private func prompt(_ layout: FlightLayout) -> some View {
      switch layout.card {
      case .clear:
        if let question = console.display.clear {
          ClearToLand(small: layout.compact) {
            impact(.medium)
            console.clearToLand(question)
          } wait: {
            impact(.light)
            console.waitToLand(question)
          }
        } else if preview == .blocked {
          ClearToLand(small: layout.compact) { previewLand() } wait: {}
        }
      case .offer:
        if let offer = console.display.offer {
          LiveQuestion(console: console, offer: offer, layout: layout).id(offer.question.id)
        }
      case .recovery:
        if preview == .unknown {
          Button {
            preview = .reconnect
            entered = console.tick
          } label: { Text("Reconnect").panelAction() }
        } else {
          Button {
            impact(.medium)
            console.confirmGround()
          } label: { Text("It’s on the ground").panelAction() }
            .accessibilityIdentifier("drone.onGround")
        }
      case .door:
        if let door = console.display.door {
          Label(door.text, systemImage: door.fits ? "clock" : "door.left.hand.open")
            .font(.instrument(.label, strong: true)).padding(14).flightGlass()
            .accessibilityIdentifier("drone.door")
        }
      case .notice:
        if console.display.line == .below {
          KeepBelowClear(small: layout.compact)
        } else if let notice = console.display.line {
          Text(notice.rawValue).font(.instrument(.label, strong: true)).padding(14)
            .flightGlass().accessibilityIdentifier("drone.notice")
        }
      case .error:
        Label("Try again", systemImage: "exclamationmark.circle").padding(14).flightGlass()
      case .receipt:
        if let receipt = console.receipt {
          Text(receipt).font(.instrument(.body)).padding(12).cameraGlass()
        }
      case .none: EmptyView()
      }
    }

    private func viewpoint(_ layout: FlightLayout) -> RoomViewpoint {
      let size = layout.size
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
      let fill = console.isFixture && stage != .done ? 0.58 + 0.42 * coverage : 1
      let hand = adjustment
      if stage.step == 4 {
        return layout.viewpoint(
          following: following, point: position.focus, centre: centre,
          width: width, depth: depth, axis: axis, hand: hand, fraction: fill)
      }
      if map {
        centre.y = floor
        let scale = min((w - 44) / width, h * (h < 730 ? 0.372 : 0.43) / depth)
        return RoomViewpoint(
          size: size, centre: centre, sampleScale: scale, yaw: axis, overhead: true,
          fraction: 1, anchor: PlanPoint(0.5, h < 730 ? 0.465 : 0.475))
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
        DroneDollhouse(points: console.points, revision: console.revision, camera: c, greyed: position.lost)
          .shadow(color: stage == .done ? .black.opacity(0.73) : .clear, radius: 20, y: 20)
          .frame(width: size.width, height: size.height)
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

    @ViewBuilder private func feed(_ target: CGSize) -> some View {
      if console.isFixture, !position.lost, let aircraft {
        DroneDollhouse(
          points: console.points, revision: console.revision,
          camera: RoomViewpoint(
            size: target, sampleScale: target.width * 0.625, yaw: aircraft.bearing,
            overhead: false, fraction: 1, eye: aircraft.point, pitch: 0.26))
          .frame(width: target.width, height: target.height)
      } else if let frame = console.display.picture?.cgImage {
        Image(decorative: frame, scale: 1).resizable().scaledToFill()
          .frame(width: target.width, height: target.height).clipped()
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
      Group {
        HStack(spacing: 6) {
          if stage == .scanning {
            Circle().fill(HexStyle.rec).frame(width: 7, height: 7).accessibilityLabel("Recording")
          }
          Text(stage == .copy ? "USB-C" : stage == .wifi ? "On iPhone" : stage == .scanning ? "Spin" : "Scanned")
          Spacer()
          if stage == .copy || stage == .swap {
            Text(progress, format: .percent.precision(.fractionLength(0)))
          }
        }.font(.counter(.body)).padding(.horizontal, 5).lineLimit(1).minimumScaleFactor(0.6)
        ProgressView(value: progress).tint(HexStyle.ink).accessibilityLabel("Progress")
      }
    }

    @ViewBuilder private var controls: some View {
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
        slider
      case .swap where console.rehearses:
        // Nothing was recorded, so there is no battery to change and no file to copy.
        Button {
          impact(.light)
          console.flyAgain()
        } label: {
          Text("Fly again").panelAction()
        }.accessibilityIdentifier("drone.again")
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
    private var slider: some View {
      // The outline of this very drawing goes with the slide, not whatever is newest by then.
      let shown = console.display.area
      return TakeoffSlider(
        open: console.canSlide && !console.busy, starting: console.busy,
        slide: { fraction in
          impact(.medium)
          console.action(slide: fraction, shown: shown)
        }, activate: { console.action(shown: shown) }
      ).opacity(console.canSlide || console.busy ? 1 : 0.55)
    }
  }

  /// For whoever stands near the drone, not only for the one holding the phone: big enough to read
  /// from a few metres, and never in the way of a press.
  struct KeepBelowClear: View {
    let small: Bool
    var body: some View {
      Text(FlightNotice.below.rawValue)
        .font(.custom("InstrumentSans-SemiBold", fixedSize: small ? 40 : 48))
        .lineLimit(1).minimumScaleFactor(0.6).foregroundStyle(HexStyle.caution)
        .padding(12).frame(maxWidth: .infinity).flightGlass()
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
      VStack(alignment: .leading, spacing: 8) {
        Text(Self.question)
          .font(.instrument(.title, strong: true))
          .lineLimit(1).minimumScaleFactor(0.6).accessibilityIdentifier("drone.clear")
        HStack(spacing: 10) {
          Button(action: clear) {
            label("Clear").frame(maxWidth: .infinity)
              .background(HexStyle.line, in: RoundedRectangle(cornerRadius: HexStyle.small))
          }.accessibilityIdentifier("drone.clear.yes")
          Button(action: wait) {
            label("Wait").frame(maxWidth: .infinity)
              .background(HexStyle.line, in: RoundedRectangle(cornerRadius: HexStyle.small))
          }.accessibilityIdentifier("drone.clear.wait")
        }
      }.padding(10).frame(maxWidth: .infinity).flightGlass()
    }
    private func label(_ text: String) -> some View {
      Text(text).font(.instrument(.label, strong: true)).lineLimit(1)
        .frame(minHeight: small ? 44 : 48)
    }
  }

  struct TakeoffSlider: View {
    /// Not ready for a moment doesn't take the handle out of the person's hand: the slide itself is
    /// checked when they let go.
    var open = true
    /// The handle stays where the person left it until the drone has answered.
    var starting = false
    let slide: (Double) -> Void
    let activate: () -> Void
    @GestureState private var sliding: Double = 0

    var body: some View {
      GeometryReader { proxy in
        let travel = max(1, proxy.size.width - 68)
        ZStack(alignment: .leading) {
          Text("Slide to take off").lineLimit(1).minimumScaleFactor(0.6)
            .padding(.leading, 60).frame(maxWidth: .infinity).opacity(sliding > 10 || starting ? 0 : 1)
          ZStack {
            if starting { ProgressView().tint(HexStyle.ink) } else { Image(systemName: "arrow.right") }
          }.foregroundStyle(HexStyle.ink).frame(width: 56, height: 56)
          .background(HexStyle.line, in: RoundedRectangle(cornerRadius: HexStyle.small))
          .offset(x: (starting ? travel : min(travel, max(0, sliding))) + 6)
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
        .accessibilityIdentifier("drone.takeoff").accessibilityAddTraits(.isButton)
        .accessibilityAction { activate() }
        .disabled(!open && sliding == 0)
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
