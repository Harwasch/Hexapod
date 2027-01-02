#if os(iOS) && canImport(SwiftUI)
  import AVFoundation
  import DroneKit
  import Foundation
  import Observation
  import Speech
  import SwiftUI
  import UIKit
  import Voice

  private struct PhoneBackground: BackgroundTime {
    func begin(_ expired: @escaping @MainActor @Sendable () -> Void) -> Int? {
      let id = UIApplication.shared.beginBackgroundTask(withName: "Drone landing") {
        MainActor.assumeIsolated { expired() }
      }
      return id == .invalid ? nil : id.rawValue
    }
    func end(_ id: Int) {
      UIApplication.shared.endBackgroundTask(UIBackgroundTaskIdentifier(rawValue: id))
    }
  }

  /// The camera owner keeps the same AR world alive through placement. Its capture closure
  /// finishes and enqueues the ordinary phone scan before returning the sidecar.
  @MainActor struct DroneServices {
    let capture: @MainActor (@escaping @MainActor (Double) -> Void) async throws -> SpinRoom
    let phone: @MainActor () -> CGImage?
    let placement: @MainActor () -> (view: DepthView, heading: Double)?
    /// Whether the phone is still in the coordinates of its spin.
    let holds: @MainActor () -> Bool
    /// Where the phone is, for walking around an area.
    let spot: @MainActor () -> PlanPoint?
    let plan: @MainActor (String, FlightSite) async -> PlanReply
    let voice: (any VoiceInput)?
    let mission: @MainActor (DroneFlow, SpinRoom?) -> DroneMission
    let save:
      @MainActor (
        [URL], [FlightSample], @escaping @MainActor @Sendable (Double) -> Void,
        @escaping @MainActor @Sendable () -> Void
      ) async throws -> Void
  }

  /// Says one line and returns when it is out.
  @MainActor private final class Speaker: NSObject, AVSpeechSynthesizerDelegate {
    private let synthesizer = AVSpeechSynthesizer()
    private var waiter: CheckedContinuation<Void, Never>?
    func say(_ text: String) async {
      cancel()
      synthesizer.delegate = self
      await withCheckedContinuation {
        waiter = $0
        synthesizer.speak(AVSpeechUtterance(string: text))
      }
    }
    func cancel() {
      synthesizer.stopSpeaking(at: .immediate)
      waiter?.resume()
      waiter = nil
    }
    private func done() {
      waiter?.resume()
      waiter = nil
    }
    nonisolated func speechSynthesizer(
      _ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance
    ) { Task { @MainActor in done() } }
  }

  @Observable @MainActor final class DroneConsole {
    /// Planning, between the room and the drone. Nil while there is nothing to plan.
    var desk: PlanDesk?
    var receipt: String?
    private var plan: FlightPlan?
    private var hearing: Task<Void, Never>?
    private let speaker = Speaker()
    private var asking: String?
    var display = MissionDisplay(flow: DroneFlow())
    var points = [DronePoint]()
    var revision = 0
    var room: SpinRoom?
    var fraction = 0.0
    var heading = 0.55
    var tick = 0.0
    var picking = false
    var edges = [Double](repeating: 0, count: 4)
    var phone: CGImage?
    var error = false
    var busy = false
    private var mission: DroneMission?
    private var simulatedAircraft = false
    private var services: DroneServices?
    /// Set for a flight with a made-up drone in a made-up home.
    private let rehearsal: Rehearsal?
    var rehearses: Bool { rehearsal != nil }
    private let hold = LandingHold(PhoneBackground())
    private var away = false
    private var observation: Task<Void, Never>?
    private var operation: Task<Void, Never>?
    private var samples = [FlightSample]()
    private var cloud = LiveCloud(DroneCloud())
    private var generation = UUID()
    var stage: DroneStage { display.flow.stage }
    var simulated: Bool { services == nil || simulatedAircraft }
    var canSlide: Bool { services == nil || display.canLaunch }
    var isFixture: Bool { services == nil }
    var unproven: [String] { mission.map { DroneEntry.missing($0.profile) } ?? [] }
    var title: String {
      if error && !stage.needsStop { return "Try again" }
      if let desk { return desk.step.rawValue }
      // The slide counts from the moment of letting go.
      if stage == .ready, busy { return DroneStage.launch.rawValue }
      if stage == .ready, let mission {
        return DroneEntry.readyTitle(mission.profile, canLaunch: display.canLaunch)
      }
      return display.flightTitle
    }
    #if DEBUG
      private var demo = DroneWalkthrough()
      init(arguments: [String]) {
        rehearsal = nil
        demo.miss = arguments.contains("--drone-miss")
        demo.lose = arguments.contains("--drone-lose")
        demo.door = arguments.contains("--drone-door")
        demo.land = arguments.contains("--drone-land")
        display.progress.coverage = demo.coverage
      }
    #endif
    /// A flight nobody saw end comes first. It goes straight to finding and landing that drone.
    init(services: DroneServices, journal: FlightJournal = .device) {
      rehearsal = nil
      self.services = services
      if let flight = journal.pending() { display.flow = .unresolved(leg: flight.leg) }
    }

    /// Nothing to spin and nothing to pair: it opens with the drone on the floor of its home. From
    /// there on it is the same mission, guard and screen as for a real one.
    init(_ rehearsal: Rehearsal) {
      self.rehearsal = rehearsal
      services = .rehearsing(rehearsal)
      begin(rehearsal)
    }

    private func begin(_ rehearsal: Rehearsal) {
      display = MissionDisplay(flow: rehearsal.flow)
      room = rehearsal.place.room
      cloud = LiveCloud(rehearsal.cloud)
      points = rehearsal.cloud.points
      revision += 1
      lastDepth = nil
      samples = []
      receipt = nil
      error = false
    }

    func flyAgain() {
      guard let rehearsal, let services, stage == .swap || stage == .missing else { return }
      begin(rehearsal)
      connect(services)
    }

    func run() async {
      #if DEBUG
        if isFixture {
          points = await Task.detached { DroneFixture.scene() }.value
          revision += 1
        }
      #endif
      if stage == .unresolved || rehearses, mission == nil, let services { connect(services) }
      while !Task.isCancelled {
        try? await Task.sleep(for: .milliseconds(50))
        tick += 0.05
        if away && UIApplication.shared.applicationState == .active {
          away = false
          mission?.resume()
        }
        if stage.step == 1 || stage == .place { phone = services?.phone() }
        if desk?.step == .walk, let spot = services?.spot() { desk?.pass(spot) }
        attend()
        #if DEBUG
          if isFixture {
            demo.advance(0.05)
            reflect()
          }
        #endif
      }
    }
    #if DEBUG
      private func reflect() {
        display.flow = demo.flow
        display.notice = demo.notice
        if display.offer?.question.id != demo.offer?.question.id { display.offer = demo.offer }
        display.door = demo.note
        display.clear = demo.clear
        display.leftOver = demo.leftOver
        display.progress.coverage = demo.coverage
        display.body = Pose(position: demo.body, rotation: SIMD4(0, 0, 0, 1))
        fraction = demo.fraction
      }
    #endif

    func togglePause() {
      let resume = display.flow.paused
      #if DEBUG
        if isFixture {
          if resume { demo.flow.carryOn() } else { demo.flow.pause() }
          reflect()
          return
        }
      #endif
      guard let mission else { return }
      Task {
        if resume { await mission.carryOn() } else { await mission.pause() }
      }
    }

    func comeHome() {
      #if DEBUG
        if isFixture {
          demo.comeHome()
          reflect()
          return
        }
      #endif
      guard let mission else { return }
      Task { _ = await mission.comeHome() }
    }

    func stop(background: Bool = false) {
      guard stage.needsStop || (stage == .ready && busy) else { return }
      if background, let mission {
        away = true
        hold.keep(until: mission)
      }
      mission?.stop(background: background)
      display.flow.stop()
      #if DEBUG
        if isFixture {
          demo.action()
          reflect()
        }
      #endif
    }

    /// The person looked: the ground under the drone is free. `question` is the one on the screen.
    func clearToLand(_ question: LandingQuestion) {
      let pressed = ProcessInfo.processInfo.systemUptime
      #if DEBUG
        if isFixture {
          demo.answerLanding(true)
          reflect()
          return
        }
      #endif
      guard let mission else { return }
      Task { await mission.clearToLand(question, pressed: pressed) }
    }

    func waitToLand(_ question: LandingQuestion) {
      #if DEBUG
        if isFixture {
          demo.answerLanding(false)
          reflect()
          return
        }
      #endif
      guard let mission else { return }
      Task { await mission.waitToLand(question) }
    }

    /// The person has the drone in hand, or sees it on the ground, and it no longer answers.
    func confirmGround() {
      guard let mission else { return }
      Task { await mission.confirmGround() }
    }

    func exit() {
      stop(background: true)
      observation?.cancel()
      operation?.cancel()
      quiet()
      generation = UUID()
      if let mission { Task { await mission.leave() } }
    }

    // MARK: Planning

    func submit() {
      guard let services, let request = desk?.submit(), let site = desk?.plan.site else { return }
      quiet()
      Task {
        let reply = await services.plan(request.words, site)
        desk?.receive(reply, for: request.id)
      }
    }

    func listen() {
      guard let voice = services?.voice, desk?.step == .mission else { return }
      desk?.listen()
      hearing?.cancel()
      hearing = Task {
        do {
          var heard = TranscriptAccumulator()
          for try await part in try await voice.start() {
            guard !Task.isCancelled, desk?.step == .listening else { return }
            heard.receive(part)
            desk?.words = heard.text
          }
        } catch {}
        // The microphone is gone. What it heard still counts, nothing heard goes back to typing.
        if !Task.isCancelled && desk?.step == .listening { submit() }
      }
    }

    func heard() {
      guard let voice = services?.voice else { return }
      Task { await voice.stop() }
    }

    func planBack() {
      quiet()
      if desk?.back() == false { desk = nil }
    }

    /// Reviewed. The yes that counts comes later, with the slide under this same outline.
    func confirmPlan() {
      guard let services, let desk, desk.reviewing else { return }
      plan = desk.plan
      self.desk = nil
      connect(services)
    }

    private func quiet() {
      hearing?.cancel()
      hearing = nil
      speaker.cancel()
      services?.voice?.cancel()
    }

    // MARK: The question in flight

    /// `offer` is the one that was on the screen under the finger, or when the words were spoken.
    func answer(_ choice: MissionAnswer.Choice, _ offer: FlightOffer) {
      #if DEBUG
        if isFixture {
          demo.answer(choice)
          reflect()
          return
        }
      #endif
      guard let mission else { return }
      quiet()
      Task {
        guard
          await mission.answer(
            MissionAnswer(questionID: offer.question.id, choice: choice),
            seen: offer.question.target.area, pictureMs: offer.door?.pictureMs),
          // Nothing is added by a yes to a door. The flight says what became of it.
          offer.door == nil || choice != .scan
        else { return }
        let text =
          switch choice {
          case .scan: offer.question.target.area.name + " added"
          case .notNow: "Skipped"
          case .dontAsk: "Questions off"
          }
        receipt = text
        UIAccessibility.post(notification: .announcement, argument: text)
        try? await Task.sleep(for: .milliseconds(1700))
        if receipt == text { receipt = nil }
      }
    }

    /// Ask each question once out loud, then listen until it is gone.
    private func attend() {
      // A "yes" into the room must not be heard while the other question is about the ground.
      let offer = display.clear == nil ? display.offer : nil
      guard offer?.question.id != asking else { return }
      quiet()
      asking = offer?.question.id
      // Never a permission question over a flight. The buttons are always there.
      guard let offer, let voice = services?.voice,
        AVAudioApplication.shared.recordPermission == .granted,
        SFSpeechRecognizer.authorizationStatus() == .authorized
      else { return }
      hearing = Task {
        await speaker.say(offer.text)
        do {
          guard !Task.isCancelled else { return }
          for try await part in try await voice.start() where part.isFinal {
            guard !Task.isCancelled, asking == offer.question.id else { return }
            if let choice = spokenChoice(part.text) {
              answer(choice, offer)
              return
            }
          }
        } catch {}
      }
    }

    /// Pass the `display.area` that is drawn on the Ready screen: no outline seen, no flight.
    func action(slide: Double = 1, shown: ShownMission? = nil, uv: PlanPoint? = nil) {
      if stage.needsStop {
        stop()
        return
      }
      guard !busy else { return }
      error = false
      #if DEBUG
        if isFixture {
          if let uv, stage == .place {
            guard (0.31...0.8).contains(uv.y) else { return }
            demo.launch = World((uv.x - 0.5) * 3, 0.12, (uv.y - 0.5) * 3 + 1.1)
          }
          demo.action(slide)
          reflect()
          return
        }
      #endif
      guard let services else { return }
      switch stage {
      case .spin:
        display.flow.start()
        operation = Task {
          do {
            let plan = try await services.capture { self.fraction = $0 }
            let initial = await Task.detached {
              var cloud = DroneCloud()
              for key in plan.frames { cloud.add(key.depth, frame: key.picture) }
              return cloud
            }.value
            try Task.checkCancellation()
            cloud = LiveCloud(initial)
            points = initial.points
            revision += 1
            room = plan
            display.flow.mapped()
          } catch {
            display.flow = DroneFlow()
            self.error = true
          }
        }
      case .space:
        if let room { desk = PlanDesk(.room(room)) }
      case .battery:
        if let next = display.next ?? plan { desk = PlanDesk(next: next) } else { connect(services) }
      case .missing: connect(services)
      case .place where !services.holds() && display.flow.leg == 0:
        // The phone lost its place in the room, so the spin no longer says where things are.
        restart()
        error = true
      case .place:
        guard services.holds(), let mission, let room, let sample = services.placement(),
          DroneFlow.fresh(sample.view.time, at: ProcessInfo.processInfo.systemUptime)
        else {
          error = true
          return
        }
        let point =
          uv.map { sensorPoint($0, sample.view) }
          ?? room.candidate(in: sample.view, profile: mission.profile)
        guard let point,
          let pose = room.placement(
            uv: point, in: sample.view, profile: mission.profile, yaw: sample.heading)
        else {
          error = true
          return
        }
        busy = true
        operation = Task {
          defer { busy = false }
          do {
            let scan = try await Task.detached { try room.scan(launch: pose) }.value
            try Task.checkCancellation()
            try await mission.place(
              scan: scan, space: room.space, plan: plan ?? FlightPlan(.room(room)))
          } catch { self.error = true }
        }
      case .ready:
        // Not `canSlide`: the mission waits out a moment without a picture, and says no by itself.
        guard let mission else { return }
        busy = true
        operation = Task {
          if !(await mission.slide(slide, shown: shown)) && !stage.needsStop { error = true }
          busy = false
        }
      case .swap, .retry: picking = true
      default: break
      }
    }

    private func restart() {
      // Kept until the next one connects, which waits for this one to let go of the radio.
      if let mission { Task { await mission.leave() } }
      generation = UUID()
      observation?.cancel()
      display = MissionDisplay(flow: DroneFlow())
      plan = nil
    }

    var viewport = CGSize.zero
    private func sensorPoint(_ tap: PlanPoint, _ view: DepthView) -> PlanPoint {
      let w = Double(view.height)
      let h = Double(view.width)
      let scale = max(viewport.width / w, viewport.height / h)
      return PlanPoint(
        0.5 + (tap.y - 0.5) * viewport.height / (h * scale),
        0.5 - (tap.x - 0.5) * viewport.width / (w * scale))
    }

    private func connect(_ services: DroneServices) {
      observation?.cancel()
      let id = UUID()
      generation = id
      let previous = mission
      let next = services.mission(display.flow, room)
      simulatedAircraft = next.profile.simulated
      mission = next
      if !stage.needsStop { display.flow.pair() }
      observation = Task {
        // Two owners of one radio would shut each other out, so wait for the old one to let go.
        while let previous, (try? await previous.close()) == nil {
          guard !Task.isCancelled else {
            Task { await previous.leave() }
            return
          }
          try? await Task.sleep(for: .milliseconds(500))
        }
        guard !Task.isCancelled else { return }
        await next.connect()
        for await snapshot in next.displays {
          let value = snapshot.display
          guard !Task.isCancelled, generation == id else { break }
          // A made-up drone already stands where the person would have put it.
          if let place = rehearsal?.place, value.flow.stage == .place {
            await settle(next, place)
            continue
          }
          // The word of a turned-down take-off can arrive before the "Starting" it ended.
          let turnedDown = display.flow.stage == .launch && value.flow.stage == .ready
          display = value
          if value.flow.stage.needsStop {
            busy = false
            error = false
          } else if turnedDown { error = true }
          if let depth = value.depth, let frame = value.picture, frame.time == depth.time,
            depth.time > (lastDepth ?? -.infinity)
          {
            lastDepth = depth.time
            let updated = await cloud.add(depth, frame: frame)
            guard generation == id else { break }
            points = updated
            revision += 1
          }
        }
      }
    }
    private var lastDepth: Double?
    private var settled: UUID?

    private func settle(_ mission: DroneMission, _ place: SimulatedPlace) async {
      guard settled != generation else { return }
      settled = generation
      do {
        let scan = try await Task.detached { try place.room.scan(launch: place.launch) }.value
        try await mission.place(
          scan: scan, space: place.room.space, plan: FlightPlan(.room(place.room)))
      } catch { self.error = true }
    }

    func swap() {
      #if DEBUG
        if isFixture {
          demo.swap()
          reflect()
          return
        }
      #endif
      guard let saved = display.checkpoint, let mission else { return }
      samples += display.log
      display.flow.swap(saved)
      display.offer = nil
      generation = UUID()
      observation?.cancel()
      operation = Task { await mission.leave() }
    }

    func imported(_ urls: [URL]) {
      guard !urls.isEmpty, let services else { return }
      generation = UUID()
      observation?.cancel()
      if let mission { Task { await mission.leave() } }
      display.flow.copy()
      fraction = 0
      let log = samples + display.log
      operation = Task {
        let access = urls.filter { $0.startAccessingSecurityScopedResource() }
        defer { for url in access { url.stopAccessingSecurityScopedResource() } }
        do {
          try await services.save(urls, log, { self.fraction = $0 }, { self.display.flow.copied() })
          display.flow.saved()
        } catch { display.flow.failed() }
      }
    }
  }
#endif
