#if os(iOS) && canImport(SwiftUI)
  import SwiftUI
  import UIKit

  // A standalone design rehearsal. It never connects to an aircraft, guide or microphone.
  enum MissionPanel: String {
    case mission = "Mission"
    case listening = "Listening"
    case thinking = "Thinking"
    case unclear = "Not understood"
    case draw = "Draw edge"
    case walk = "Walk edge"
    case review = "Review"
    case wires = "Overhead wires?"
    case confirmed = "Confirmed"
    case connect = "Hold button"
    case ready = "Ready"
    case done = "Saved"
    case explore = "Exploring"
    case landed = "Landed"
    case remaining = "Next battery"
    var step: Int {
      switch self {
      case .mission, .listening, .thinking, .unclear: 1
      case .connect: 3
      case .ready, .explore: 4
      case .landed, .done: 5
      default: 2
      }
    }
  }

  struct MissionPreview: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduce
    @Environment(\.dynamicTypeSize) private var type
    @State private var plan: ReviewPlan
    @State private var confirmed: ReviewPlan?
    @State private var panel: MissionPanel
    @State private var selected = 0
    @State private var volume = false
    @State private var words = ""
    @State private var elapsed = 0.0
    @State private var answer: QuestionChoice?
    @State private var answeredAt: Double?
    @State private var interrupted = false
    @State private var receipt: String?
    var offline = false
    var thinkingSeconds = 1.6
    var place: MissionPlace { plan.place }
    private var reviewing: Bool { panel == .review || panel == .remaining }
    private var focus: Double {
      if reduce { return asking ? 1 : 0 }
      guard !plan.nextBattery && (plan.canOffer || answer != nil) else { return 0 }
      func ramp(_ t: Double) -> Double {
        let f = min(1, max(0, t / 0.44))
        return f * f * (3 - 2 * f)
      }
      return ramp(elapsed - 2.16) * (1 - ramp(elapsed - (answeredAt ?? 10.665)))
    }
    private var asking: Bool {
      panel == .explore && !plan.nextBattery && plan.canOffer && answer == nil && elapsed >= 2.16
        && elapsed < 10.665
    }

    init(_ place: MissionPlace, panel: MissionPanel = .mission, offline: Bool = false) {
      _plan = State(initialValue: ReviewPlan(place))
      _panel = State(initialValue: panel)
      self.offline = offline
    }
    var body: some View {
      GeometryReader { proxy in
        let size = proxy.size
        let small = size.height < 730
        let inset = max(proxy.safeAreaInsets.bottom, size.height * (small ? 0.04 : 0.056))
        ZStack {
          RadialGradient(
            colors: [HexStyle.up, HexStyle.bg], center: .center, startRadius: 0,
            endRadius: size.width * 0.68)
          if panel.step == 1 || panel.step == 5 { scene(size) }
          if panel == .done {
            RoundIcon(symbol: "checkmark")
              .position(x: size.width / 2, y: size.height * 0.744).accessibilityHidden(true)
          }
          if panel == .connect {
            TimelineView(.animation(minimumInterval: 0.06, paused: reduce)) { tick in
              let phase = reduce ? 0 : tick.date.timeIntervalSinceReferenceDate / 1.2
              PairingArtwork(size: size, stage: .confirm, phase: phase)
            }
          }
          if panel == .explore {
            QuestionFlight(plan: plan, elapsed: elapsed, focus: focus)
          }
          VStack(spacing: 0) {
            heading(small)
            if panel.step == 2 || panel == .ready {
              MissionOutlineView(
                plan: $plan, selected: selected, volume: volume,
                editable: panel != .ready && panel != .confirmed && panel != .walk,
                draw: panel == .draw,
                walked: panel == .walk ? elapsed / 5 : nil
              )
              .padding(.vertical, 12)
            } else {
              Spacer(minLength: 0)
            }
            VStack(spacing: small ? 10 : 14) { controls(size) }
              .padding(.horizontal, 20).padding(.bottom, inset)
          }.padding(.top, size.height * (small ? 0.13 : 0.15))
            .animation(reduce ? nil : .easeOut(duration: 0.24), value: asking)
          HStack {
            if panel.step < 4 || panel == .ready {
              Button(action: back) {
                RoundIcon(symbol: panel.step == 1 ? "xmark" : "chevron.left")
              }
              .accessibilityLabel(panel.step == 1 ? "Close" : "Back")
            }
            Spacer()
            SimulatedTag()
          }.frame(height: 44).padding(.horizontal, 20).padding(
            .top, max(proxy.safeAreaInsets.top, size.height * (small ? 0.04 : 0.065))
          )
          .frame(maxHeight: .infinity, alignment: .top)
          if let receipt {
            Text(receipt).padding(.horizontal, 16).padding(.vertical, 6)
              .cameraGlass().position(
                x: size.width / 2, y: size.height * 0.54
              ).allowsHitTesting(false)
              .task {
                try? await Task.sleep(for: .milliseconds(1700))
                if !Task.isCancelled { self.receipt = nil }
              }
          }
        }.foregroundStyle(HexStyle.ink).font(.instrument(.body)).buttonStyle(.plain)
      }.ignoresSafeArea(.container).preferredColorScheme(.dark).statusBarHidden()
        .interactiveDismissDisabled(panel == .explore)
        .task(id: panel) { await animate(panel) }
        .onChange(of: plan) { _, newPlan in
          if let confirmed, confirmed != newPlan {
            self.confirmed = nil
            if panel == .confirmed { panel = .review }
          }
        }
        .onChange(of: panel) { _, newValue in
          UIAccessibility.post(notification: .screenChanged, argument: newValue.rawValue)
        }
    }

    private func scene(_ size: CGSize) -> some View {
      TimelineView(.animation(minimumInterval: 0.06, paused: reduce)) { tick in
        let phase = reduce ? 0 : tick.date.timeIntervalSinceReferenceDate / 1.2
        let camera = RoomViewpoint(
          size: size, centre: World(0, place == .room ? 1 : 0.24, 0),
          sampleScale: min(size.width * 0.132, size.height * (panel == .landed ? 0.068 : 0.088)),
          yaw: 0.55 + 0.1 * sin(phase * 0.35), overhead: false, fraction: 1, pitch: 0.68,
          anchor: PlanPoint(0.5, panel == .landed ? 0.385 : 0.5))
        MissionSurface(place: place, camera: camera)
          .mask(
            LinearGradient(
              stops: [
                .init(color: .clear, location: 0.14), .init(color: .white, location: 0.28),
                .init(color: .white, location: 0.46),
                .init(color: panel == .landed ? .clear : .white, location: 0.69),
              ], startPoint: .top,
              endPoint: .bottom))
      }
    }
    private func heading(_ small: Bool) -> some View {
      HStack(alignment: .bottom) {
        MissionHeading(title: panel.rawValue, step: panel.step, compact: small && panel == .explore)
        Spacer(minLength: 4)
        if reviewing {
          Picker("View", selection: $volume) {
            Text("Map").tag(false)
            Text("3D").tag(true)
          }.pickerStyle(.segmented).frame(width: small ? 112 : 125)
        }
      }.padding(.horizontal, 20)
    }
    @ViewBuilder private func controls(_ size: CGSize) -> some View {
      let small = size.height < 730
      switch panel {
      case .mission, .listening, .thinking: entry(small)
      case .unclear:
        Button("Draw edge") { manual(.draw) }.buttonStyle(MissionButton())
        Button("Walk edge") { manual(.walk) }.buttonStyle(MissionButton(primary: false))
      case .draw, .walk:
        Button(panel == .draw ? "Review" : "Finish") { panel = .review }.buttonStyle(
          MissionButton())
      case .review, .remaining: review(small)
      case .wires:
        Button("Wires checked") {
          plan.wiresChecked = true
          selected = 0
          panel = .review
        }.buttonStyle(MissionButton())
      case .confirmed:
        HStack {
          Text(plan.areas.count == 2 ? "1 area" : "\(plan.areas.count-1) areas")
          Spacer()
          heightText
          Spacer()
          packs
        }
        HStack(spacing: 10) {
          Button("Edit") { back() }.buttonStyle(MissionButton(primary: false))
          Button(plan.nextBattery ? "Continue" : "Pair drone") {
            guard confirmed == plan else {
              back()
              return
            }
            elapsed = 0
            interrupted = false
            answeredAt = nil
            answer = nil
            panel = .connect
          }.buttonStyle(MissionButton())
        }
      case .connect:
        Text("Hold").panelAction()
          .onLongPressGesture(minimumDuration: 1) { panel = .ready }
          .accessibilityAddTraits(.isButton).accessibilityAction { panel = .ready }
      case .ready:
        heightText
        TakeoffSlider(slide: { _ in panel = .explore }, activate: { panel = .explore })
      case .done:
        Button {
          dismiss()
        } label: {
          Label("Done", systemImage: "checkmark").panelAction()
        }
      case .explore: VStack(spacing: 0) { flight(small) }
      case .landed: landing
      }
    }
    private func entry(_ small: Bool) -> some View {
      HStack(spacing: 8) {
        if panel == .listening {
          MissionWave().frame(maxWidth: .infinity)
          Button {
            panel = .thinking
          } label: {
            MissionInputIcon(symbol: "stop.fill", small: small)
          }
          .accessibilityLabel("Finish speaking")
        } else {
          TextField(
            "Scan request", text: $words,
            prompt: Text(place.example).foregroundColor(HexStyle.mute),
            axis: .vertical
          )
          .lineLimit(1...4).submitLabel(.send).onSubmit(submit).disabled(panel == .thinking)
          if panel == .thinking {
            if reduce { Image(systemName: "ellipsis") } else { ProgressView() }
          } else {
            Button {
              words = place.example
              panel = .listening
            } label: {
              MissionInputIcon(symbol: "mic", emphasized: words.isEmpty, small: small)
            }.accessibilityLabel("Speak mission")
            if !words.isEmpty {
              Button(action: submit) {
                MissionInputIcon(symbol: "arrow.up", small: small)
              }
              .accessibilityLabel("Review request")
            }
          }
        }
      }.font(.instrument(small ? .body : .label)).padding(.leading, small ? 12 : 19).padding(
        .trailing, 10
      )
      .padding(.vertical, small ? 7 : 11)
      .background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.large)).overlay(
        RoundedRectangle(cornerRadius: HexStyle.large).strokeBorder(HexStyle.ink.opacity(0.22)))
    }
    private var heightText: some View {
      Text("\(plan.height,format:.number) m max").monospacedDigit()
    }
    private var packs: some View {
      Text(plan.batteries == 1 ? "1 battery" : "\(plan.batteries) batteries")
    }
    private func adjust(_ direction: Double) -> some View {
      Button {
        let next = plan.height + direction * (place == .room ? 0.1 : 1)
        plan.height = min(place.limit, max(0.5, (next * 10).rounded() / 10))
      } label: {
        Text(direction < 0 ? "−" : "+").font(.instrument(.title)).frame(width: 44, height: 44)
          .background(
            HexStyle.up, in: Circle())
      }.disabled(direction < 0 ? plan.height <= 0.5 : plan.height >= place.limit)
        .accessibilityLabel(direction < 0 ? "Lower height limit" : "Raise height limit")
    }
    @ViewBuilder private func review(_ small: Bool) -> some View {
      let shown = plan
      HStack(spacing: 6) {
        ForEach(Array(plan.areas.enumerated()), id: \.element.id) { i, area in
          Button {
            selected = i
          } label: {
            let group =
              type >= .xxLarge
              ? AnyLayout(VStackLayout(spacing: 3)) : AnyLayout(HStackLayout(spacing: 5))
            group {
              Text(area.avoid ? "×" : String(i + 1)).font(.instrument(.caption)).frame(
                width: 19, height: 19
              )
              .overlay(Circle().stroke())
              Text(area.name).multilineTextAlignment(.center)
            }.padding(.vertical, 4).frame(maxWidth: .infinity, minHeight: 46).background(
              HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.small)
            )
            .overlay(
              RoundedRectangle(cornerRadius: HexStyle.small).strokeBorder(
                lineWidth: i == selected ? 1.5 : 0))
          }.foregroundStyle(area.avoid ? HexStyle.caution : HexStyle.ink)
            .accessibilityLabel((area.avoid ? "Avoid " : "Scan ") + area.name)
            .accessibilityAddTraits(i == selected ? .isSelected : [])
        }
      }.font(.instrument(small ? .caption : .body))
      ViewThatFits(in: .horizontal) {
        HStack(spacing: 3) {
          adjust(-1)
          Spacer()
          heightText
          Spacer()
          adjust(1)
          Spacer()
          band
          Spacer()
          packs
        }.fixedSize(horizontal: true, vertical: false)
        VStack(spacing: 3) {
          HStack(spacing: 5) {
            adjust(-1)
            Spacer()
            heightText
            Spacer()
            adjust(1)
            Spacer()
            band
          }
          packs
        }
      }.font(.instrument(small ? .caption : .body))
      let needsWires = place == .property && !plan.wiresChecked
      Button(needsWires ? "Check wires" : "Confirm") {
        guard plan == shown else { return }
        volume = false
        if needsWires {
          selected = plan.areas.count - 1
          panel = .wires
        } else {
          confirmed = shown
          panel = .confirmed
        }
      }.buttonStyle(MissionButton())
    }
    private var band: some View {
      Text("±\(place.error,format:.number) m").foregroundStyle(HexStyle.mute).accessibilityLabel(
        "Outline error plus or minus \(place.error,format:.number) metres")
    }

    @ViewBuilder private func flight(_ small: Bool) -> some View {
      let progress = min(1, elapsed / 13.5)
      let percent = plan.nextBattery ? 0.63 + 0.37 * progress : 0.63 * progress
      let z = AircraftImage.demo(
        .explore, time: progress * 6, home: place.location(place.home), from: nil
      ).point.z
      let height = min(
        1.32 * place.units, max(0, plan.height - z * place.slope * place.units) * 0.76)
      let battery = Int((84 - (plan.nextBattery ? 44 : 68) * progress).rounded())
      if asking {
        AreaQuestion(place: place, small: small, reply: reply)
          .allowsHitTesting(reduce || elapsed >= 2.16 + 0.38 + 0.12)
          .transition(
            reduce
              ? .identity
              : .asymmetric(
                insertion: .opacity.animation(
                  .easeOut(duration: 0.24).delay(0.38)),
                removal: .identity))
      }
      FlightReadout(small: small) {
        HStack {
          Circle().fill(HexStyle.rec).frame(width: 7, height: 7)
          Text("\(height,format:.number.precision(.fractionLength(1))) m")
          Spacer()
          Text("\(Int((percent*100).rounded()))%")
          Spacer()
          Image(systemName: battery > 60 ? "battery.100percent" : "battery.25percent")
          Text("\(battery)%")
        }.font(.counter(.body)).lineLimit(1).minimumScaleFactor(0.6).padding(.horizontal, 5)
        ProgressView(value: percent).tint(HexStyle.ink).accessibilityLabel("Scanned")
      }
      Button {
        interrupted = true
        finish()
      } label: {
        FlightStopLabel()
      }
      .accessibilityIdentifier("drone.stop").accessibilitySortPriority(2)
    }
    private func reply(_ choice: QuestionChoice) {
      guard asking else { return }
      answeredAt = elapsed
      answer = choice
      if choice == .yes { accept() }
      receipt =
        choice == .yes ? place.extra.name + " added" : choice == .mute ? "Questions off" : "Skipped"
      UIAccessibility.post(notification: .announcement, argument: receipt)
    }
    private func accept() {
      if !plan.areas.contains(place.extra) {
        plan.areas.insert(place.extra, at: plan.areas.count - 1)
      }
      answer = .yes
    }
    @ViewBuilder private var landing: some View {
      let pending = Array(plan.areas.dropFirst(interrupted ? 0 : 1))
      let missing = pending.filter { !$0.avoid }.map(\.name)
      let offer = (!plan.nextBattery || interrupted) && !missing.isEmpty
      if !plan.nextBattery || interrupted {
        VStack(alignment: .leading, spacing: 6) {
          Text("Missing").foregroundStyle(HexStyle.mute)
          Text(missing.isEmpty ? "None" : missing.joined(separator: " · ")).font(
            .instrument(.title))
        }.frame(maxWidth: .infinity, alignment: .leading)
      }
      if answer == .unanswered {
        Button {
          accept()
        } label: {
          HStack {
            VStack(alignment: .leading, spacing: 0) {
              Text("Unanswered").font(.instrument(.caption)).foregroundStyle(HexStyle.mute)
              Text(place.extra.name)
            }
            Spacer()
            Image(systemName: "plus")
          }.padding(.horizontal, 13).padding(.vertical, 6)
        }
        .buttonStyle(MissionButton(primary: false))
      }
      if offer {
        Button("Next battery") {
          plan.areas = pending
          plan.wiresChecked = false
          plan.nextBattery = true
          selected = 0
          volume = false
          confirmed = nil
          panel = .remaining
        }.buttonStyle(MissionButton())
      }
      Button("Copy files") { panel = .done }.buttonStyle(MissionButton(primary: !offer))
    }
    private func finish() {
      if answer == nil && !plan.nextBattery && plan.canOffer && elapsed >= 2.16 {
        answer = .unanswered
      }
      if plan.areas.first?.name == "Grounds" {
        plan.areas.replaceSubrange(
          0...0,
          with: [
            ReviewArea("South", [-2.47, -0.4, 2.47, 1.58]),
            ReviewArea("North", [-2.47, -2.31, 2.47, -0.4]),
          ])
      }
      panel = .landed
    }
    private func back() {
      switch panel {
      case .mission: dismiss()
      case .confirmed:
        confirmed = nil
        panel = plan.nextBattery ? .remaining : .review
      case .connect, .ready: panel = .confirmed
      case .wires: panel = .review
      default: reset()
      }
    }
    private func reset() {
      plan = ReviewPlan(place)
      confirmed = nil
      answer = nil
      selected = 0
      volume = false
      words = ""
      panel = .mission
    }
    private func manual(_ action: MissionPanel) {
      plan.source = action == .draw ? "drawn" : "walked"
      plan.areas.replaceSubrange(
        0...1, with: [ReviewArea("My area", [-1.9, -place.depth * 0.78, 0.1, 0.1])])
      elapsed = 0
      panel = action
    }
    private func submit() {
      words = words.trimmingCharacters(in: .whitespacesAndNewlines)
      if !words.isEmpty { panel = .thinking }
    }
    private func match() {
      let request = words.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: ".!"))
      guard !offline, thinkingSeconds < 8 else {
        panel = .unclear
        return
      }
      if request == "scan my entire property" || request == "scan my property" {
        plan = ReviewPlan(.property)
        plan.areas.replaceSubrange(
          0...1, with: [ReviewArea("Grounds", [-2.47, -2.31, 2.47, 1.58])])
      } else if request == "scan the northwest corner of the factory" {
        plan = ReviewPlan(.factory)
      } else if let place = MissionPlace.allCases.first(where: {
        $0.example.lowercased() == request
      }) {
        plan = ReviewPlan(place)
      } else {
        panel = .unclear
        return
      }
      panel = .review
    }
    private func animate(_ current: MissionPanel) async {
      let duration: Double
      switch current {
      case .listening: duration = 2.3
      case .thinking: duration = min(8, thinkingSeconds)
      case .walk: duration = 5
      case .explore: duration = 13.5
      default: return
      }
      let start = ProcessInfo.processInfo.systemUptime
      do {
        if current == .walk || current == .explore {
          repeat {
            try await Task.sleep(for: .milliseconds(60))
            elapsed = ProcessInfo.processInfo.systemUptime - start
          } while elapsed < duration
        } else {
          try await Task.sleep(for: .seconds(duration))
        }
        guard panel == current, !Task.isCancelled else { return }
        switch current {
        case .listening: panel = .thinking
        case .thinking: match()
        case .walk: panel = .review
        case .explore: finish()
        default: break
        }
      } catch { return }
    }
  }

  #if DEBUG
    #Preview("Property") { MissionPreview(.property) }
    #Preview("Factory") { MissionPreview(.factory) }
    #Preview("Living room") { MissionPreview(.room) }
    #Preview("Offline question") { MissionPreview(.property, panel: .explore, offline: true) }
    #Preview("Large type") {
      MissionPreview(.factory, panel: .review).environment(\.dynamicTypeSize, .xxxLarge)
    }
  #endif
#endif
