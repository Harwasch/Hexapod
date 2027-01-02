#if os(iOS) && canImport(SwiftUI)
  import SwiftUI

  struct MissionButton: ButtonStyle {
    var primary = true
    func makeBody(configuration: Configuration) -> some View {
      Group {
        if primary {
          configuration.label.panelAction()
        } else {
          configuration.label.font(.instrument(.label, strong: true))
            .frame(maxWidth: .infinity, minHeight: 56)
            .background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.large))
            .overlay(RoundedRectangle(cornerRadius: HexStyle.large).strokeBorder(HexStyle.line))
        }
      }.foregroundStyle(HexStyle.ink).opacity(configuration.isPressed ? 0.74 : 1)
    }
  }

  extension View {
    func flightGlass(radius: CGFloat = HexStyle.large) -> some View {
      let shape = RoundedRectangle(cornerRadius: radius)
      return background(HexStyle.up.opacity(0.64), in: shape)
        .background(.ultraThinMaterial, in: shape)
        .overlay(shape.strokeBorder(HexStyle.ink.opacity(0.20)).allowsHitTesting(false))
    }

    fileprivate func flightBox(_ box: CGRect) -> some View {
      frame(width: box.width, height: box.height).position(x: box.midX, y: box.midY)
    }
  }

  struct FlightFade: View {
    var body: some View {
      LinearGradient(
        stops: [
          .init(color: HexStyle.bg.opacity(0.84), location: 0),
          .init(color: HexStyle.bg.opacity(0.50), location: 0.16),
          .init(color: .clear, location: 0.34),
          .init(color: .clear, location: 0.55),
          .init(color: HexStyle.bg.opacity(0.24), location: 0.81),
          .init(color: HexStyle.bg.opacity(0.36), location: 1),
        ], startPoint: .top, endPoint: .bottom
      ).allowsHitTesting(false).accessibilityHidden(true)
    }
  }

  struct FlightHeading: View {
    let layout: FlightLayout
    let title: String
    let simulated: Bool
    let altitude, battery: Double?
    let ahead: WayAhead?
    var recording = false

    var body: some View {
      VStack(alignment: .leading, spacing: layout.compact ? 6 : 11) {
        HStack(spacing: 8) {
          if simulated { SimulatedTag() }
          Spacer(minLength: 0)
          if recording {
            Circle().fill(HexStyle.rec).frame(width: 7, height: 7).accessibilityLabel("Recording")
          }
          if !layout.lost, let altitude, altitude.isFinite {
            Label {
              Text("\(altitude, format: .number.precision(.fractionLength(1))) m")
            } icon: { Image(systemName: "arrow.up") }
            .accessibilityLabel("Altitude \(altitude, format: .number.precision(.fractionLength(1))) metres")
          }
          if let battery, (0...100).contains(battery) {
            Label("\(Int(battery))%", systemImage: battery <= 20 ? "battery.25percent" :
              battery > 60 ? "battery.75percent" : "battery.50percent")
              .foregroundStyle(battery <= 20 ? HexStyle.caution : HexStyle.ink)
              .accessibilityLabel("Battery \(Int(battery)) percent")
          }
        }.font(.counter(.body))
        HStack(spacing: 8) {
          if layout.stage == .paused { Image(systemName: "pause.fill") }
          if layout.stage == .home { Image(systemName: "house") }
          Text(title).font(.custom("InstrumentSans-SemiBold", size: layout.compact ? 30 : 34,
            relativeTo: .largeTitle)).tracking(-1)
            .accessibilityAddTraits(.isHeader).accessibilityIdentifier("drone.stage")
        }.font(.instrument(.title)).foregroundStyle(layout.lost ? HexStyle.caution : HexStyle.ink)
        if !layout.lost, layout.stage != .home, let time = flightTime(ahead?.secondsLeft) {
          Label(time, systemImage: "clock").font(.counter(.label))
        }
      }.lineLimit(1).minimumScaleFactor(0.62).shadow(color: .black, radius: 4)
        .padding(.horizontal, layout.stop.minX)
        .padding(.top, layout.compact ? 16 : max(56, layout.size.height * 0.066))
        .frame(maxHeight: .infinity, alignment: .top).allowsHitTesting(false)
    }
  }

  struct FlightControls<Feed: View, Card: View>: View {
    let layout: FlightLayout
    @Binding var following: Bool
    let paused, mayPause, mayComeHome: Bool
    let togglePause, comeHome, stop, touchStop: () -> Void
    let heading: FlightHeading
    let hasCamera: Bool
    @State private var expanded = false
    @ViewBuilder var feed: (CGSize) -> Feed
    @ViewBuilder var card: () -> Card

    var body: some View {
      ZStack {
        // The user can look through the camera without changing the scan underneath.
        if expanded && hasCamera {
          feed(layout.size).frame(width: layout.size.width, height: layout.size.height)
            .clipped().contentShape(Rectangle())
            .onTapGesture { expanded = false }
            .accessibilityElement(children: .ignore).accessibilityLabel("Back to scan")
            .accessibilityAddTraits(.isButton).accessibilityAction { expanded = false }
          FlightFade()
        }
        heading
        if layout.card == .none {
          viewRow.flightBox(layout.slot)
        } else {
          card().flightBox(layout.slot)
        }
        command(paused ? "Resume" : "Pause", paused ? "play.fill" : "pause.fill",
          box: layout.pause, enabled: paused || mayPause, action: togglePause)
          .accessibilityIdentifier("drone.pause")
        command("Come home", "house", box: layout.home, enabled: mayComeHome, action: comeHome)
          .accessibilityIdentifier("drone.home")
        Button(action: stop) {
          Label("Stop", systemImage: "stop.fill")
            .font(.instrument(.title, strong: true)).foregroundStyle(HexStyle.bg)
            .frame(width: layout.stop.width, height: layout.stop.height)
            .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.large))
            .contentShape(Rectangle())
        }.simultaneousGesture(DragGesture(minimumDistance: 0).onChanged { _ in touchStop() })
          .accessibilityIdentifier("drone.stop").accessibilitySortPriority(2)
          .flightBox(layout.stop)
      }.frame(width: layout.size.width, height: layout.size.height)
        .lineLimit(1).minimumScaleFactor(0.65)
        .onChange(of: hasCamera) { _, available in if !available { expanded = false } }
    }

    private func command(_ text: String, _ icon: String, box: CGRect, enabled: Bool,
      action: @escaping () -> Void) -> some View {
      Button(action: action) {
        HStack(spacing: 6) {
          if !layout.largeText { Image(systemName: icon) }
          Text(text)
        }.font(.instrument(.label, strong: true)).opacity(enabled ? 1 : 0.48)
          .frame(width: box.width, height: box.height)
          .flightGlass(radius: 16).contentShape(Rectangle())
      }.accessibilityLabel(text).disabled(!enabled).flightBox(box)
    }

    private var viewRow: some View {
      HStack(alignment: .bottom, spacing: 8) {
        mode("Follow", "viewfinder", follow: true)
        mode("Room", "cube", follow: false)
        Button { expanded.toggle() } label: {
          if expanded {
            HStack(spacing: 5) {
              if !layout.largeText { Image(systemName: "video") }
              Text("Camera")
            }.foregroundStyle(HexStyle.live)
              .frame(width: layout.cameraSize.width, height: layout.viewHeight).cameraGlass()
              .overlay(Capsule().strokeBorder(HexStyle.live, lineWidth: 2))
          } else {
            thumbnail
          }
        }.disabled(!hasCamera).opacity(hasCamera ? 1 : 0.48)
          .accessibilityLabel("Camera").accessibilityAddTraits(expanded ? .isSelected : [])
      }.font(.instrument(.body, strong: true))
    }

    private var thumbnail: some View {
      let size = layout.cameraSize
      return ZStack(alignment: .bottom) {
        HexStyle.up.opacity(0.6)
        if hasCamera { feed(size) }
        LinearGradient(colors: [.clear, .black.opacity(0.86)], startPoint: .top, endPoint: .bottom)
        HStack(spacing: 5) {
          if !layout.largeText { Image(systemName: "video") }
          Text("Camera")
        }.padding(.bottom, 7)
      }.frame(width: size.width, height: size.height)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(HexStyle.ink.opacity(0.24)))
    }

    private func mode(_ name: String, _ symbol: String, follow: Bool) -> some View {
      let disabled = follow && layout.lost
      let selected = !disabled && !expanded && following == follow
      return Button {
        expanded = false
        following = follow
      } label: {
        HStack(spacing: 5) {
          if !layout.largeText { Image(systemName: symbol) }
          Text(name)
        }.foregroundStyle(selected ? HexStyle.live : HexStyle.ink)
          .frame(width: layout.viewWidth, height: layout.viewHeight).cameraGlass()
          .overlay(Capsule().strokeBorder(selected ? HexStyle.live : HexStyle.line,
            lineWidth: selected ? 2 : 1))
          .contentShape(Capsule())
      }.disabled(disabled).opacity(disabled ? 0.48 : 1)
        .accessibilityLabel(name).accessibilityAddTraits(selected ? .isSelected : [])
    }
  }

  struct MissionHeading: View {
    let title: String
    let step: Int
    var compact = false
    @Environment(\.accessibilityReduceMotion) private var reduced

    var body: some View {
      VStack(alignment: .leading, spacing: 6) {
        HStack(spacing: 5) {
          Text("0\(step)").font(.counter(.body)).foregroundStyle(HexStyle.mute)
          ForEach(1...5, id: \.self) { i in
            Capsule().fill(i == step ? HexStyle.ink : i < step ? HexStyle.mute : HexStyle.line)
              .frame(width: i == step ? 24 : 14, height: 3)
          }
        }.accessibilityHidden(true)
        Text(title).placeTitle(compact ? .title : .display).minimumScaleFactor(0.55)
          .accessibilityAddTraits(.isHeader).accessibilityIdentifier("drone.stage")
          .contentTransition(.opacity)
          .animation(reduced ? nil : .easeOut(duration: 0.24), value: title)
      }.allowsHitTesting(false)
    }
  }

  struct MissionInputIcon: View {
    let symbol: String
    var emphasized = true
    var small: Bool

    var body: some View {
      Image(systemName: symbol)
        .foregroundStyle(HexStyle.ink).frame(width: small ? 46 : 52, height: small ? 46 : 52)
        .background(HexStyle.line, in: Circle())
        .overlay(Circle().strokeBorder(HexStyle.ink.opacity(emphasized ? 0.35 : 0), lineWidth: 1.5))
    }
  }

  struct MissionWave: View {
    @Environment(\.accessibilityReduceMotion) private var reduce
    var small = false
    var body: some View {
      TimelineView(.animation(minimumInterval: 0.06, paused: reduce)) { context in
        let phase = reduce ? 0 : context.date.timeIntervalSinceReferenceDate * 4.18
        HStack(spacing: small ? 2 : 4) {
          ForEach(0..<5, id: \.self) { i in
            let size = [0.22, 0.58, 0.95, 0.58, 0.22][i]
            let gain = reduce ? 1 : 0.675 + 0.325 * cos(phase + Double(i))
            Capsule().frame(width: small ? 3 : 4, height: (small ? 19 : 40) * size * gain)
          }
        }.frame(height: small ? 19 : 40)
      }.accessibilityElement().accessibilityLabel(small ? "Listening for yes or no" : "Listening")
    }
  }
#endif
