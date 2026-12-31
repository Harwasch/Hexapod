#if DEBUG
  import DroneKit
  import DroneSimulated
  import Foundation

  /// DEBUG-only UI rehearsal. All flight transitions still go through the telemetry reducer.
  /// There is no aircraft, server, account or network in this path.
  struct DroneWalkthrough {
    var flow = DroneFlow()
    var fraction = 0.0
    var coverage = 0.18
    var launch = World(0.48, 0.12, 1.55)
    var body: World {
      guard flow.stage.needsStop, flow.stage != .launch, flow.stage != .land else { return launch }
      return World(sin(coverage * 2 * Double.pi) * 1.1, 1.32, cos(coverage * 2 * Double.pi) * 1.4)
    }
    private var readings = AircraftReadings(seed: 2)
    private var time = 0.0
    private var elapsed = 0.0
    var miss = false
    var lose = false

    private mutating func sample(
      _ flight: Telemetry.Flight, phase: FlightWish.Phase = .hover,
      state: PoseEstimate.State = .locked, battery: Double = 84
    ) {
      // UI transitions are sparse. Sample a short burst in the interval
      // leading up to each scripted transition.
      for i in (1...4).reversed() {
        readings.enqueue(
          Telemetry(
            receivedAt: time - Double(i) * 0.05, flight: flight, motorsOn: flight != .grounded,
            batteryPercent: battery, height: flight == .grounded ? 0 : body.y, velocity: .zero,
            attitude: .zero, gimbalPitch: 0, recording: phase == .explore))
      }
      let t = readings.receive(at: time)
      flow.receive(t, now: time)
      let pose = Pose(position: body, rotation: SIMD4(0, 0, 0, 1))
      flow.tracked(
        PoseEstimate(
          time: time, state: state, body: pose, camera: pose, error: 0.03,
          confidence: 0.9), phase: phase, now: time)
    }
    mutating func action(_ slide: Double = 1) {
      let previous = flow.stage
      switch previous {
      case .spin: flow.start()
      case .space, .battery, .missing: flow.pair()
      case .confirm: flow.link(.joining)
      case .place: flow.placed()
      case .ready:
        sample(.grounded)
        _ = flow.slide(slide, now: time)
      case .swap: flow.copy()
      default: if previous.needsStop { flow.stop() }
      }
      if flow.stage != previous {
        elapsed = 0
        fraction = 0
      }
    }

    mutating func swap() {
      readings = AircraftReadings(seed: 3)
      flow.swap(Data([1]))
      elapsed = 0
    }
    mutating func advance(_ seconds: Double) {
      guard seconds.isFinite, seconds > 0 else { return }
      elapsed += seconds
      time += seconds
      let previous = flow.stage
      func finished(_ duration: Double) -> Bool { elapsed >= duration }
      switch previous {
      case .scanning:
        fraction = min(1, elapsed / 4.2)
        if finished(4.2) { flow.mapped() }
      case .searching where finished(1.7):
        flow.link(miss ? .lost("fixture") : .confirmOnDrone)
        miss = false
      case .joining where finished(1.7): flow.link(.ready)
      case .launch where finished(1.2): sample(.flying, phase: .turn)
      case .turn:
        fraction = min(1, elapsed / 1.9)
        if finished(1.9) { sample(.flying, state: .searching) }
      case .lock where finished(1.7): sample(.flying, phase: .explore)
      case .explore:
        coverage =
          flow.leg == 0 ? 0.22 + 0.41 * min(1, elapsed / 6) : 0.63 + 0.37 * min(1, elapsed / 6)
        if lose && finished(2.5) {
          sample(.flying, state: .lost)
          lose = false
        } else if finished(6) {
          if flow.leg == 0 {
            sample(.flying, phase: .goHome, battery: 16)
          } else {
            sample(.landing)
          }
        }
      case .stop where finished(1.4), .low where finished(1.8), .lost where finished(2.1):
        sample(.landing, battery: flow.telemetry?.batteryPercent ?? 84)
      case .land where finished(2.1):
        sample(.grounded)
        _ = flow.landed(now: time)
      case .copy:
        fraction = min(1, elapsed / 3.2)
        if finished(3.2) { flow.copied() }
      case .wifi where finished(2.2): flow.saved()
      default: break
      }
      if flow.stage != previous {
        elapsed = 0
        fraction = 0
      }
    }
  }
#endif
