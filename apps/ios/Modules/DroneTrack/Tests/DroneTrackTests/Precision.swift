import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

@Test func surveyedAgreementAndVelocity() async throws {
  try await checkAgreement(DroneTracker(), stamped: false)
  try await checkAgreement(DroneTracker(), stamped: true)
}

private func checkAgreement(_ tracker: isolated DroneTracker, stamped: Bool) throws {
  let keys = [-0.075, 0.075].map { x in
    var v = Room.view(Room.pose(x), 1 + x)
    if stamped { v.depth.positionBound = 0.012 }
    return v
  }
  try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  var precise = 0
  var locked = 0
  var readings = AircraftReadings(seed: 2)
  for i in 0..<20 {
    let t = Double(i) / 10
    let x = 0.03 * sin(t * 3)
    let v = XYZ(0.09 * cos(t * 3), 0, 0)
    let info = Telemetry(
      receivedAt: t, flight: .flying, height: 1.3, velocity: v, attitude: .zero, gimbalPitch: 0)
    let view = Room.view(Room.pose(x), t)
    let p = tracker.track(view.picture, telemetry: readings.sample(info))
    guard p.usableLock else { continue }
    locked += 1
    let a = tracker.mapStats!
    let actual = distance(p.body!.position - view.depth.camera.position)
    #expect(actual <= p.positionBound(age: 0))
    #expect(distance((p.velocity ?? .zero) - v) <= 3 * max(0.01, p.velocityError))
    if a.precise != 0 {
      precise += 1
      #expect(a.anchored == 1 && p.positionBound(age: 0) >= 0.012)
    }
    if i == 10 {
      print(
        "Simulated repeated anchor", stamped, "geometry", a.geometry, "quality", a.quality,
        "innovation", a.innovation, "bound", p.positionBound(age: 0), "actual", actual)
    }
  }
  #expect(locked > 10)
  if stamped { #expect(precise > 0) } else { #expect(precise == 0) }
}

@Test func speedRequiresContinuousCorroboration() {
  for v in [0.0, 0.3, 0.6] {
    var check = SpeedCheck()
    let speed = XYZ(v, 0, 0)
    func radius(_ i: Int, _ input: XYZ?, _ strong: Bool = true) -> Double {
      3
        * check.sigma(
          time: Double(i) / 10, packet: input, optical: speed, fused: speed, precise: strong,
          noise: nil, lead: 0, clock: ExposureClock())
    }
    let initial = radius(0, speed)
    for i in 1...10 { _ = radius(i, speed) }
    let steady = radius(11, speed)
    #expect(steady < initial)
    let hidden = hypot(0.34, 0.12) * (1 - exp(-3 * ExposureClock().sigma / 0.12))
    #expect(steady >= hidden + sqrt(3) * 0.09 + 0.09 * v - 1e-12)
    #expect(radius(12, speed + XYZ(0.34, 0, -0.12)) >= 0.36)
    #expect(radius(13, nil) > steady)
    #expect(radius(17, speed) > steady)
    #expect(radius(18, speed, false) > steady)
  }
}

@Test func speedThroughGustAndLostPicture() async throws {
  for speed in [0.0, 0.3, 0.6] { try await traverse(DroneTracker(), speed: speed) }
}

private func traverse(_ tracker: isolated DroneTracker, speed: Double) throws {
  let keys = (-4...4).map { i in
    var key = Room.view(Room.pose(Double(i) * 0.15), Double(i + 5) / 10)
    key.depth.positionBound = 0.012
    return key
  }
  try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  var bounds = [Double]()
  var errors = [Double]()
  var worst = 0.0
  var readings = AircraftReadings(seed: 2)
  for i in 0...23 where i != 17 {
    let t = Double(i) / 10
    // A smooth 12 cm gust. A deliberately delayed speed reading misses
    // the onset. Add residual hover motion so the video is not frozen.
    func motion(_ t: Double) -> (Double, Double) {
      let u = min(1, max(0, (t - 1.1) / 1.2))
      let gust = 0.12 * pow(sin(Double.pi * u), 2)
      let v = 0.1 * Double.pi * sin(2 * Double.pi * u)
      return ((t - 1.1) * speed + gust + 0.005 * sin(6 * t), speed + v + 0.03 * cos(6 * t))
    }
    let (x, v) = motion(t)
    let view = Room.view(Room.pose(x), t)
    let measured = motion(t - 0.11 + 0.012 * sin(8 * t)).1
    let info = Telemetry(
      receivedAt: t, flight: .flying, height: 1.3, velocity: [measured * 1.02 + 0.01, 0, 0],
      attitude: .zero, gimbalPitch: 0)
    let p = tracker.track(view.picture, telemetry: readings.sample(info))
    guard p.usableLock else { continue }
    let bound = 3 * max(0.01, p.velocityError)
    let error = distance((p.velocity ?? .zero) - XYZ(v, 0, 0))
    #expect(error <= bound, "speed \(speed) picture \(i)")
    #expect(distance(p.body!.position - view.depth.camera.position) <= p.positionBound(age: 0))
    if (2...11).contains(i) {
      bounds.append(bound)
      errors.append(error)
    }
    worst = max(worst, error / bound)
  }
  #expect(bounds.count >= 5)
  print(
    "Simulated speed", speed, "steady locks", bounds.count, "median",
    FlightLog().percentile(bounds, 0.5), "actual", FlightLog().percentile(errors, 0.5),
    "worst ratio", worst)
}

@Test func speedAtTheEdgeOfADraught() {
  // Same observations up to the exposure. Packet time is hidden and
  // an edge can arrive after its sample, before the camera exposure.
  for tau in [0.12, 0.16, 0.22] {
    for lag in [0.06, 0.12, 0.18] {
      for creep in [0.0, 0.3] {
        let gust = XYZ(0.34, 0, -0.12)
        let v = XYZ(creep, 0, 0)
        var check = SpeedCheck()
        var clock = ExposureClock()
        func velocity(_ t: Double) -> XYZ {
          v + gust * (1 - exp(-max(0, t) / tau))
        }
        func position(_ t: Double) -> XYZ {
          v * t + gust * (max(0, t) - tau * (1 - exp(-max(0, t) / tau)))
        }
        for i in 0..<22 {
          let t = Double(i) / 10
          clock.advance(to: t)
          let u = t - 1.04
          let packet = velocity(u - lag + 0.01 * sin(t * 37)) * 1.02
          let optical = (position(u) - position(u - 0.1)) / 0.1
          let fused = (packet + optical) / 2
          let speed = check.current(
            time: t, position: position(u), packet: packet, fused: fused,
            fixed: true, lead: 0)
          let sigma = check.sigma(
            time: t, packet: packet, optical: optical, fused: speed,
            precise: true, noise: nil, lead: 0, clock: clock)
          #expect(distance(velocity(u) - speed!) <= 3 * sigma)
        }
      }
    }
  }
}

@Test func correlatedChordsBoundTheEndpoint() {
  for tau in [0.12, 0.16, 0.22] {
    for creep in [0.0, 0.15, 0.30] {
      for start in [1.001, 1.055, 1.099] {
        var filter = VisualSpeed()
        var qualified = 0
        let common = XYZ(0.038, 0.012, -0.070)
        let gust = XYZ(0.34, 0, -0.12)
        let base = XYZ(creep, 0, 0)
        for i in 0...28 where i != 19 {
          let time = Double(i) / 10
          let t = max(0, time - start)
          let v = base + gust * (1 - exp(-t / tau))
          let p = common + base * time + gust * (t - tau * (1 - exp(-t / tau)))
          let estimate = filter.measure(
            time: time + 0.015 * sin(time * 17), position: p * 1.035,
            optical: v, packet: i % 3 == 0 ? nil : base, fixed: true, differential: 0.009)
          if i == 20 { #expect(estimate == nil) }
          if let estimate {
            #expect(distance(estimate.velocity - v) <= estimate.radius)
            if i < 10 {
              qualified += 1
              #expect(estimate.radius < 0.55)
            }
          }
        }
        #expect(qualified > 0)
        let broken = filter.measure(
          time: 3, position: .zero, optical: .zero, packet: .zero, fixed: false, differential: 0)
        #expect(broken == nil)
      }
    }
  }
}

@Test func packetClockFollowsOnlyTheAppliedCorrection() {
  func budget(_ weight: Double, packet: Bool = true, derivative: Bool = true) -> CaptureBudget {
    CaptureBudget(
      velocity: XYZ(0.6, 0, 0), motionSigma: derivative ? 0.2 : 1.15,
      derivative: derivative, packet: packet, clock: 0.11, influence: weight)
  }
  #expect(budget(0).clock == 0)
  #expect(budget(1).clock == 0.6 * 0.11)
  #expect(budget(0.18).clock == 0.6 * 0.11 * 0.18)
  #expect(budget(1, packet: false).clock == 0)
  #expect(budget(0).exposure == budget(1).exposure)
  #expect(budget(0, derivative: false).exposure == 1.15 * 0.08 / sqrt(3.0))
  #expect(budget(0, derivative: false).exposure > budget(0).exposure)
}
