@testable import DroneSimulated
import DroneKit
import Testing

/// Force the plant into the doorway for a fault injection independent of
/// FlightGuard. It cannot be flown through the guard under these assumptions.
@Test func simulatedDraughtAttacksMidDoor() async throws {
  var world = SimulatedWorld(home: 1)
  let centre = try #require(world.doorway)
  world.launch.position.z = centre.z - 0.03
  for duration in [0.65, 4.0] {
    let drone = SimulatedDrone(world: world)
    _ = await drone.connect()
    try await drone.takeOff()
    _ = await drone.advance(by: 4)
    for _ in 0..<12 {
      await drone.setSticks(.init(right: 0, up: 0, forward: 0.10 / 3, turn: 0))
      _ = await drone.advance()
    }
    let before = await drone.state()
    #expect(!before.contact)
    #expect(abs(before.truth.body.position.z - (centre.z - 0.06)) < 0.03)
    await drone.loseStationHold() // retain the forced exposure without station keeping
    await drone.setDraught(.init(k: 1, near: 2, far: 2, duration: duration))
    var after = before
    for _ in 0..<400 {
      after = await drone.advance(by: 0.01)
      if after.contact { break }
    }
    print("Simulated mid-door 2 m/s", duration, "hit", after.contact,
      "time", after.now - before.now, "m/s", after.truth.velocity.x, "x", after.truth.body.position.x)
    #expect(after.contact == (duration > 1))
    if after.contact { #expect(after.truth.velocity.x > 0.7) }
  }
}

@Test func shelfAndCornersShareOneWashAllowance() {
  let world = SimulatedWorld(home: 1)
  let books = world.boxes.filter { $0.finish == .enamel && $0.low.y == 0.92 }
  #expect(books.count == 15)
  let book = books[7]
  for gap in [0.05, 0.20, 0.35, 0.46] {
    let point = SIMD3(book.high.x + gap, 1.02, (book.low.z + book.high.z) / 2)
    let wash = world.obstaclePush(at: point)
    let speed = (wash * wash).sum().squareRoot()
    let nearest = world.boxes.filter { $0.high.y > 0 }.map { $0.distance(from: point) }.min()!
    #expect(speed > 0)
    #expect(speed <= 0.12 * max(0, 1 - nearest / 0.47) + 1e-12)
  }
}

@Test func delayedHoldHasFiniteExcursionEvenAcrossReversals() {
  for k in [0.24, 0.54, 1, 2, 3] {
    for delay in [0.35, 0.70] {
      var plant = GustResponse()
      plant.delay = delay
      plant.authority = 3
      var x = 0.0, peak = 0.0
      for tick in 0..<20000 {
        let wind: Double = tick < 8500 ? 0.45 : tick < 17000 ? -0.45 : tick % 7 < 2 ? 0.45 : -0.45
        x += plant.advance(wind: wind, k: k, failed: false, dt: 0.007)
        peak = max(peak, abs(x))
        if tick == 8400 { #expect(abs(x - 0.45 * delay) < 0.000001) }
        if tick == 16900 { #expect(abs(x + 0.45 * delay) < 0.000001) }
      }
      #expect(peak <= delay * 0.45 + 1e-10)
    }
  }
}

@Test func holdAtMidDoorAndLossAtTheEdge() async throws {
  var world = SimulatedWorld(home: 1)
  let centre = try #require(world.doorway)
  world.launch.position.z = centre.z - 0.03
  for (k, air) in [(3.0, 0.45), (1.0, 2.0)] {
    for mode in ["hold", "stressed", "lost", "late loss"] {
      let drone = SimulatedDrone(world: world)
      _ = await drone.connect()
      try await drone.takeOff()
      _ = await drone.advance(by: 4)
      for _ in 0..<12 {
        await drone.setSticks(.init(right: 0, up: 0, forward: 0.10 / 3, turn: 0))
        _ = await drone.advance()
      }
      let start = await drone.state()
      #expect(abs(start.truth.body.position.z - (centre.z - 0.06)) < 0.03)
      if mode == "stressed" { await drone.stressHold() }
      if mode == "lost" { await drone.loseStationHold() }
      await drone.setDraught(.init(k: k, near: air, far: air))
      var state = start
      for i in 0..<800 {
        if i == 35 && mode == "late loss" { await drone.loseStationHold() }
        state = await drone.advance(by: 0.01)
        if state.contact { break }
      }
      print("HOLD mid-door", k, air, mode, "contact", state.contact, "s", state.now - start.now,
        "m/s", state.truth.velocity.x, "x", state.truth.body.position.x)
      if mode == "lost" || mode == "late loss" {
        #expect(state.telemetry.landingDemanded && state.contact)
      } else if air == 0.45 {
        #expect(!state.contact && abs(state.truth.velocity.x) < 0.06)
      } else {
        #expect(state.contact)
      }
    }
  }
}

@Test func stationLossNextToOneWallWithLandingObeyed() async throws {
  // No guard or pilot reaction credit. Apply LAND once the telemetry
  // demand has arrived and another 100 ms of dispatch has elapsed.
  var world = SimulatedWorld(home: 0)
  world.boxes = [world.boxes[0], SimBox([1.45,0,-2], [1.55,3,2], .blank, 0)]
  for (k, air) in [(3.0, 0.45), (1.0, 2.0)] {
    for faultAt in [0, 35, 70] {
      let drone = SimulatedDrone(world: world)
      _ = await drone.connect()
      try await drone.takeOff()
      _ = await drone.advance(by: 4)
      await drone.stressHold()
      await drone.setDraught(.init(k: k, near: air, far: air))
      var firstDemand: Int?
      var state = await drone.state()
      for tick in 0..<800 {
        if tick == faultAt { await drone.loseStationHold() }
        state = await drone.advance(by: 0.01)
        if state.telemetry.landingDemanded { firstDemand = firstDemand ?? tick }
        if let firstDemand, tick == firstDemand + 10 { try await drone.land() }
        if state.contact || state.flight == .grounded { break }
      }
      print("HOLD single wall", air, "loss tick", faultAt, "contact", state.contact,
        "m/s", state.truth.velocity.x, "x", state.truth.body.position.x)
      #expect(firstDemand != nil)
      if air == 0.45 {
        #expect(state.flight == .grounded && !state.contact && state.minimumClearance > 0.08)
      } else {
        #expect(state.contact)
      }
    }
  }
}
