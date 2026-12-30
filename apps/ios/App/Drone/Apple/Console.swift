#if os(iOS) && canImport(SwiftUI)
  import DroneKit
  import Foundation
  import Observation
  import SwiftUI
  import UIKit

  /// The camera owner keeps the same AR world alive through placement. Its capture closure
  /// finishes and enqueues the ordinary phone scan before returning the sidecar.
  @MainActor struct DroneServices {
    let capture: @MainActor (@escaping @MainActor (Double) -> Void) async throws -> SpinRoom
    let phone: @MainActor () -> CGImage?
    let placement: @MainActor () -> (view: DepthView, heading: Double)?
    let mission: @MainActor (DroneFlow) -> DroneMission
    let save:
      @MainActor (
        [URL], [FlightSample], @escaping @MainActor @Sendable (Double) -> Void,
        @escaping @MainActor @Sendable () -> Void
      ) async throws -> Void
  }

  @Observable @MainActor final class DroneConsole {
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
    private var observation: Task<Void, Never>?
    private var operation: Task<Void, Never>?
    private var samples = [FlightSample]()
    private var cloud = DroneCloud()
    private var generation = UUID()
    var stage: DroneStage { display.flow.stage }
    var simulated: Bool { services == nil || simulatedAircraft }
    var canSlide: Bool { services == nil || display.canLaunch }
    var isFixture: Bool { services == nil }
    var title: String {
      if error && !stage.needsStop { return "Try again" }
      if stage == .ready, let mission {
        if !FlightGuardCore.eligible(mission.profile) { return "Locked" }
        if !display.canLaunch { return "Locking on" }
      }
      return stage.rawValue
    }
    #if DEBUG
      private var demo = DroneWalkthrough()
      init(arguments: [String]) {
        demo.miss = arguments.contains("--drone-miss")
        demo.lose = arguments.contains("--drone-lose")
        display.progress.coverage = demo.coverage
      }
    #endif
    init(services: DroneServices) { self.services = services }

    func run() async {
      #if DEBUG
        if isFixture {
          points = await Task.detached { DroneFixture.scene() }.value
          revision += 1
        }
      #endif
      while !Task.isCancelled {
        try? await Task.sleep(for: .milliseconds(50))
        tick += 0.05
        if stage.step == 1 || stage == .place { phone = services?.phone() }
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
        display.progress.coverage = demo.coverage
        display.body = Pose(position: demo.body, rotation: SIMD4(0, 0, 0, 1))
        fraction = demo.fraction
      }
    #endif

    func stop(background: Bool = false) {
      guard stage.needsStop || (stage == .ready && busy) else { return }
      mission?.stop(background: background)
      display.flow.stop()
      #if DEBUG
        if isFixture {
          demo.action()
          reflect()
        }
      #endif
    }

    func exit() {
      stop(background: true)
      observation?.cancel()
      operation?.cancel()
      generation = UUID()
      if let mission { Task { try? await mission.close() } }
    }

    func action(slide: Double = 1, uv: PlanPoint? = nil) {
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
            cloud = initial
            points = initial.points
            revision += 1
            room = plan
            display.flow.mapped()
          } catch {
            display.flow = DroneFlow()
            self.error = true
          }
        }
      case .space, .battery, .missing:
        connect(services)
      case .place:
        guard let mission, let room, let sample = services.placement(),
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
            try await mission.place(scan: scan, space: room.space)
          } catch { self.error = true }
        }
      case .ready:
        guard let mission, canSlide else { return }
        busy = true
        operation = Task {
          if !(await mission.slide(slide)) && !stage.needsStop { error = true }
          busy = false
        }
      case .swap, .retry: picking = true
      default: break
      }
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
      let next = services.mission(display.flow)
      simulatedAircraft = next.profile.simulated
      mission = next
      display.flow.pair()
      observation = Task {
        try? await previous?.close()
        guard !Task.isCancelled else { return }
        await next.connect()
        for await snapshot in next.displays {
          let value = snapshot.display
          guard !Task.isCancelled, generation == id else { break }
          display = value
          if value.flow.stage.needsStop {
            busy = false
            error = false
          }
          if let depth = value.depth, let frame = value.picture, frame.time == depth.time,
            depth.time > (lastDepth ?? -.infinity)
          {
            lastDepth = depth.time
            let current = cloud
            let updated = await Task.detached {
              var copy = current
              copy.add(depth, frame: frame)
              return copy
            }.value
            guard generation == id else { break }
            cloud = updated
            points = updated.points
            revision += 1
          }
        }
      }
    }
    private var lastDepth: Double?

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
      generation = UUID()
      observation?.cancel()
      operation = Task { try? await mission.close() }
      self.mission = nil
    }

    func imported(_ urls: [URL]) {
      guard !urls.isEmpty, let services else { return }
      generation = UUID()
      observation?.cancel()
      if let mission { Task { try? await mission.close() } }
      mission = nil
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

  #if DEBUG
    @objc(HexDronePresenter) @MainActor final class HexDronePresenter: NSObject {
      @objc static func presentIfRequested() {
        guard DroneEntry.launch(),
          let root = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .first(where: { $0.activationState == .foregroundActive })?.keyWindow?
            .rootViewController
        else { return }
        let screen = DroneScreen(
          console: DroneConsole(arguments: ProcessInfo.processInfo.arguments))
        let controller = UIHostingController(rootView: screen)
        controller.modalPresentationStyle = .fullScreen
        root.present(controller, animated: false)
      }
    }
  #endif
#endif
