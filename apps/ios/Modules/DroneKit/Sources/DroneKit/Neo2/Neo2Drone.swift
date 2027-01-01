import Foundation

/// A single connection owner. The public initializer is always bench locked. Even direct calls
/// through the Drone protocol cannot arm this uncalibrated model or send a movement command.
public actor Neo2Drone: Drone, MotionRevoking, ProtectedDescent {
  private let journal: RecoveryJournal
  private var unresolved: Bytes?
  private var recovering = false
  private var claim: UnresolvedFlight?
  private var lastAirborne = -Double.infinity
  private let owner = UUID()
  private let gate = SendGate()
  nonisolated func revokeMotion() { gate.revoke(stop: true) }
  public nonisolated let profile: DroneProfile
  private let ble: any Neo2BLE
  private let udp: any Neo2UDP
  private let identity = NeoIdentity()
  private var events: DroneEventBuffer?
  private var reader: Task<Void, Never>?
  private var timer: Task<Void, Never>?
  private var connection = UUID()
  private var wire = SWUDP()
  private var service: Service
  private var decoder = DUMLStream()
  private var observations = Observations()
  private var video = HEVC()
  private var numbers = SequenceNumbers()
  private var deadline = 0.0
  private var started: Double?
  private var ready = false
  private var landing = false
  private var landAccepted = false
  private var touchdown = Touchdown()
  private var lifted = false
  private var nextSticks = 0.0
  private var input = StickInput()
  private var sendingRecord = false
  private struct Pending {
    let packet: DUML
    let sent: Double
    var response: UInt8?
  }
  private var commands: [UInt16: Pending] = [:]
  private var now: Double { ProcessInfo.processInfo.systemUptime }

  public init(ble: any Neo2BLE, udp: any Neo2UDP) {
    journal = .device
    self.ble = ble
    self.udp = udp
    service = Service(identity: identity)
    // Specified outline and placeholder intrinsics for preview only. No measured stick mapping or proof.
    profile = DroneProfile(model: "DJI Neo 2", simulated: false,
      halfExtents: DroneProfile.neo2HalfExtents,
      lens: Lens(fx: 0.55, fy: 0.98, cx: 0.5, cy: 0.5, calibrated: false),
      gimbalRange: (-Double.pi / 6)...0, fullStick: nil, flightSeconds: 0, outlineWidth: DroneProfile.neo2Width)
  }

  #if os(Linux) && DEBUG
  // Test target only. No such initializer on Apple platforms or in release builds.
  init(loopbackBLE: any Neo2BLE, loopbackUDP: any Neo2UDP,
    journal: RecoveryJournal = RecoveryJournal(file: nil)) {
    self.journal = journal
    ble = loopbackBLE
    udp = loopbackUDP
    service = Service(identity: identity)
    profile = DroneProfile(model: "Simulated Neo 2", simulated: true,
      halfExtents: DroneProfile.neo2HalfExtents,
      lens: Lens(fx: 0.55, fy: 0.98, cx: 0.5, cy: 0.5, calibrated: true),
      gimbalRange: (-Double.pi / 6)...0,
      fullStick: StickCalibration(right: 1, up: 0.8, forward: 1, turn: 1, braking: 0.6, takeOffExcursion: 1.2), flightSeconds: 720,
      outlineWidth: DroneProfile.neo2Width)
  }
  #endif

  // Dropping an unopened claim must not strand the radio. The durable flight
  // remains unresolved for the next owner.
  deinit { RadioOwner.shared.release(owner) }

  public var rawProximity: Data? { observations.ring }

  // Acquire before opening the radio. Hold the same exclusive owner through
  // transport retries, including when no aircraft can answer after relaunch.
  func claimUnresolvedFlight() throws -> UnresolvedFlight? {
    guard events == nil, claim == nil, RadioOwner.shared.acquire(owner) else {
      throw DroneFailure.refused("Already connected")
    }
    defer { if claim == nil { RadioOwner.shared.release(owner) } }
    guard let peer = try journal.pending() else { return nil }
    unresolved = peer
    recovering = true
    landing = true
    revokeMotion()
    let receipt = UnresolvedFlight()
    claim = receipt
    return receipt
  }

  func confirmGroundByPersonPress(_ receipt: UnresolvedFlight) async throws {
    guard receipt === claim, let peer = unresolved, !ready, !service.ready(now),
      now - lastAirborne > 0.5, try journal.pending() == peer
    else { throw DroneFailure.refused("Recovery not releasable") }
    try journal.clear()
    claim = nil
    unresolved = nil
    observations = Observations(order: observations.order)
    lifted = false
    await close()
  }

  public func connect() -> AsyncStream<DroneEvent> {
    guard events == nil, claim != nil || RadioOwner.shared.acquire(owner) else {
      return AsyncStream { $0.yield(.link(.lost("Already connected"))); $0.finish() }
    }
    do {
      let saved = try journal.pending()
      if claim != nil && saved != unresolved { throw DroneFailure.refused("Changed flight") }
      unresolved = saved
    } catch {
      if claim == nil { RadioOwner.shared.release(owner) }
      return AsyncStream { $0.yield(.link(.lost("Recovery data"))); $0.finish() }
    }
    let output = DroneEventBuffer()
    let stream = output.stream
    events = output
    beginSession()
    return stream
  }

  private func beginSession() {
    gate.reset()
    recovering = unresolved != nil
    if recovering { revokeMotion() }
    connection = UUID()
    wire = SWUDP()
    service = Service(identity: identity, expectedPeer: unresolved)
    observations = Observations(order: observations.order)
    touchdown = Touchdown()
    decoder = DUMLStream()
    video = HEVC()
    ready = false
    landing = recovering
    landAccepted = false
    lifted = false
    takeOffAt = recovering ? now : nil
    started = nil
    input = StickInput()
    nextSticks = 0
    nextAck = 0
    let id = connection
    deadline = now + 25
    events?.yield(.link(.searching))
    reader = Task { await self.open(id) }
    timer = Task { await self.watch(id) }
  }

  private func open(_ id: UUID) async {
    do {
      let stream = try await ble.open()
      var pairing = Pairing(identity)
      var parser = DUMLStream()
      try Task.checkCancellation()
      try await ble.write(Data(pairing.request.encode()))
      for await data in stream {
        guard id == connection, data.count <= 512 else { throw DroneFailure.notConnected }
        for packet in parser.ingest(Bytes(data)) {
          let waiting = pairing.needsButton
          for response in try pairing.handle(packet) {
            try await ble.write(Data(response.encode()))
          }
          if !waiting && pairing.needsButton { events?.yield(.link(.confirmOnDrone)) }
        }
        if pairing.passphrase != nil { break }
      }
      guard id == connection, let ssid = pairing.ssid, let key = pairing.passphrase else {
        throw DroneFailure.notConnected
      }
      events?.yield(.link(.joining))
      try await udp.join(ssid: ssid, passphrase: key)
      try Task.checkCancellation()
      let datagrams = try await udp.open(host: profile.simulated ? "127.0.0.1" : "192.168.2.1", port: 9003)
      try Task.checkCancellation()
      deadline = now + 18
      started = now
      for await data in datagrams {
        guard id == connection else { return }
        if data.count <= 1472 { try await receive(Bytes(data), at: now) }
      }
    } catch { /* Never expose framework errors containing peer names or Wi-Fi secrets. */ }
    if id == connection { await lost("Link lost") }
  }

  private func watch(_ id: UUID) async {
    var nextSyn = 0.0
    var due = ContinuousClock.now
    while connection == id && !Task.isCancelled {
      let time = now
      if time >= deadline || service.failed {
        await lost("Link timed out")
        return
      }
      do {
        if started != nil {
          if wire.flags == nil {
            if time >= nextSyn {
              nextSyn = time + 0.25
              try await gate.ticket(until: now + 0.65).send(Data(wire.syn), via: udp)
            }
          } else {
            try await tick(time)
          }
        }
        due = max(due + .milliseconds(10), ContinuousClock.now)
        try await Task.sleep(until: due, clock: .continuous)
      } catch {
        if connection == id { await lost("Link lost") }
        return
      }
    }
  }

  private var nextAck = 0.0

  private func tick(_ time: Double) async throws {
    if ready && (!service.ready(time) || (unresolved != nil
      && time - (observations.latest?.receivedAt ?? started ?? time) > 2)) {
      ready = false
      input = StickInput()
      throw DroneFailure.notConnected
    }
    if service.ready(time), time >= nextSticks {
      nextSticks = nextSticks > time - 0.05 ? nextSticks + 0.05 : time + 0.05
      let sample = observations.fresh(time)
      if sample?.flight != .landing && sample?.flight != .grounded && (lifted || sample?.motorsOn == true) {
        let value = input.value(at: time, telemetry: sample, profile: profile, landing: landing)
        let packet = DUML.sticks(value, numbers.next())
        let expiry = value == .neutral ? time + 0.05 : min(time + 0.05, input.expiry(profile))
        do { try await send(service.wrap(packet), moving: value != .neutral, expiry: expiry) }
        catch DroneFailure.timedOut { /* Discard an expired or revoked tick. */ }
      }
    }
    for message in service.tick(time) { try await send(message) }
    if time >= nextAck {
      nextAck = time + 0.02
      try await gate.ticket(until: now + 0.65).send(Data(wire.qos()), via: udp)
    }
  }

  private func send(_ packet: DUML, moving: Bool = false, expiry: Double? = nil,
    permit: LandingPermit? = nil) async throws {
    try Task.checkCancellation()
    let bytes = wire.qos(packet.encode())
    guard !bytes.isEmpty else { throw DroneFailure.unsupported }
    try await gate.ticket(until: expiry ?? now + 0.65, moving: moving, permit: permit).send(Data(bytes), via: udp)
  }

  private func receive(_ bytes: Bytes, at time: Double) async throws {
    guard let input = wire.receive(bytes, now: time) else { return }
    switch input {
    case .accepted:
      // The measured WLM control route requires QoS. Never replay sticks via legacy reliable sends.
      guard let flags = wire.flags, flags & 2 != 0 else { throw DroneFailure.unsupported }
    case .state(let data):
      if !data.isEmpty { try await process(data, arrival: time) }
    case .control(let deliveries):
      for block in deliveries { try await process(block.bytes, arrival: block.arrival) }
    case .video(let deliveries):
      for block in deliveries {
        for unit in video.ingest(block.bytes, arrival: block.arrival) where service.ready(time) {
          events?.yield(.video(unit))
        }
      }
    }
    if service.ready(time) {
      if !ready { events?.yield(.link(.ready)) }
      ready = true
      deadline = time + 5
    }
  }

  private func process(_ bytes: Bytes, arrival: Double) async throws {
    for outer in decoder.ingest(bytes) {
      let (responses, inner) = service.handle(outer, now: now)
      for reply in responses { try await send(reply) }
      guard let p = inner else { continue }
      if let request = commands[p.seq], p.replies(to: request.packet), arrival >= request.sent,
        let status = p.body.first, request.response == nil {
        commands[p.seq]?.response = status
      }
      if var sample = observations.receive(p, at: arrival) {
        if sample.motorsOn == true || sample.flight == .flying || sample.flight == .landing
          || sample.flight == .takingOff { lastAirborne = now }
        if sample.motorsOn == true && unresolved == nil {
          unresolved = service.peer
          recovering = true
          try journal.mark(service.peer)
        }
        if recovering { sample.landingDemanded = true }
        if sample.flight == .landing || sample.landingDemanded || sample.batteryCritical {
          revokeMotion()
          landing = true
          input = StickInput()
        }
        if touchdown.observe(sample), unresolved != nil, (0...0.5).contains(now - sample.receivedAt),
          lifted || now - (takeOffAt ?? now) >= 8 {
          if journal.file != nil, try journal.pending() != unresolved {
            throw DroneFailure.refused("Changed flight")
          }
          try journal.clear()
          claim = nil
          unresolved = nil
        }
        if sample.motorsOn == true { lifted = true }
        // The guard sees a coalesced stream and can miss a contradiction that reached
        // the adapter. Do not expose touchdown before the complete stream proves it.
        if unresolved != nil && sample.flight == .grounded { sample.flight = .unknown }
        events?.yield(.telemetry(sample))
      }
    }
  }

  private func request(_ packet: DUML, permit: LandingPermit? = nil) async throws {
    guard service.ready(now), commands.count < 12, commands[packet.seq] == nil else {
      throw DroneFailure.notConnected
    }
    let id = connection
    let sent = now
    commands[packet.seq] = Pending(packet: packet, sent: sent)
    defer { if connection == id { commands[packet.seq] = nil } }
    let launch = packet.set == 3 && packet.id == 42 && packet.body == [1]
    try await send(service.wrap(packet), moving: launch, expiry: sent + (launch ? 0.2 : 0.25), permit: permit)
    while now - sent < 0.65 {
      guard connection == id else { throw DroneFailure.notConnected }
      if let result = commands[packet.seq]?.response {
        if result == 0 { return }
        throw DroneFailure.refused("Aircraft declined")
      }
      try await Task.sleep(for: .milliseconds(10))
    }
    throw DroneFailure.timedOut
  }

  private var takeOffAt: Double?

  public func takeOff() async throws {
    guard FlightGuardCore.eligible(profile), !landing, !lifted, takeOffAt == nil,
      let sample = observations.fresh(now), sample.flight == .grounded, sample.motorsOn == false,
      let level = sample.batteryPercent, level > 20, !sample.batteryCritical else {
      throw DroneFailure.refused("Take-off locked")
    }
    try journal.mark(service.peer)
    unresolved = service.peer
    touchdown = Touchdown()
    takeOffAt = now
    try await request(.action(.takeOff, numbers.next()))
  }

  public func land() async throws {
    revokeMotion()
    landing = true
    input = StickInput()
    try await request(.action(.land, numbers.next()))
    landAccepted = true
  }

  // Raw callers lack the guard's single-use clearance evidence.
  public func confirmLanding() async throws { throw DroneFailure.refused("Protected landing") }
  public func forceLand() async throws { throw DroneFailure.refused("Protected landing") }

  func descend(confirm: Bool, permit: LandingPermit) async throws {
    guard landing, landAccepted, FlightGuardCore.eligible(profile), let t = observations.fresh(now),
      t.flight == .flying || t.flight == .landing, t.motorsOn == true
    else { throw DroneFailure.refused("Protected landing") }
    if confirm {
      guard t.flight == .landing, let at = t.confirmationRequestedAt,
        (0...0.5).contains(now - at) else { throw DroneFailure.refused("No confirmation requested") }
    } else if t.confirmationRequestedAt != nil { throw DroneFailure.refused("Confirmation pending") }
    try await request(.action(confirm ? .confirmLanding : .forceLand, numbers.next()), permit: permit)
  }

  public func setSticks(_ value: Sticks) {
    if value == .neutral { gate.revoke(stop: false) }
    input = StickInput(sticks: value, time: now)
  }

  public func setGimbal(pitch: Double) async throws {
    try await request(.pitch(pitch, numbers.next()))
  }

  public func setRecording(_ on: Bool) async throws {
    guard !sendingRecord else { throw DroneFailure.refused("Camera busy") }
    sendingRecord = true
    defer { sendingRecord = false }
    if on {
      guard !landing, observations.fresh(now)?.flight == .flying else {
        throw DroneFailure.refused("Not airborne")
      }
      if !observations.movieMode(now) {
        try await request(DUML(to: 1, seq: numbers.next(), set: 2, id: 0x10, body: [1]))
        let until = now + 1
        while now < until && !observations.movieMode(now) { try await Task.sleep(for: .milliseconds(20)) }
      }
      guard observations.movieMode(now), !landing, observations.fresh(now)?.flight == .flying else {
        throw DroneFailure.refused("Camera unavailable")
      }
    }
    try await request(.record(on, numbers.next()))
  }

  public func disconnect() async throws {
    guard unresolved == nil else { throw DroneFailure.refused("Land first") }
    if lifted || takeOffAt != nil || observations.latest != nil {
      guard touchdown.confirmed, let sample = observations.fresh(now), sample.flight == .grounded, sample.motorsOn == false,
        lifted || takeOffAt == nil || now - (takeOffAt ?? now) >= 8 else {
        throw DroneFailure.refused("Land first")
      }
    }
    await close()
  }

  private func lost(_ reason: String) async {
    events?.yield(.link(.lost(reason)))
    await close(retry: unresolved != nil)
  }

  private func close(retry: Bool = false) async {
    gate.reset()
    revokeMotion()
    connection = UUID()
    reader?.cancel()
    timer?.cancel()
    reader = nil
    timer = nil
    ready = false
    service = Service(identity: identity)
    commands.removeAll()
    takeOffAt = nil
    let generation = connection
    await udp.close()
    guard connection == generation else { return }
    await ble.close()
    guard connection == generation else { return }
    if retry && unresolved != nil {
      // Keep the stream, owner and original watchdog alive across transport generations.
      let id = connection
      reader = Task {
        try? await Task.sleep(for: .milliseconds(300))
        if id == connection && !Task.isCancelled { beginSession() }
      }
      return
    }
    events?.finish()
    events = nil
    RadioOwner.shared.release(owner)
  }
}

/// A second deadman at the model boundary. A stalled planner, stale power, session change or
/// autonomous landing must never replay motion to the aircraft.
struct StickInput {
  var sticks: Sticks = .neutral
  var time = -Double.infinity

  func expiry(_ profile: DroneProfile) -> Double {
    time + (profile.requiresDraughtProof ? Draught.hold : 0.25)
  }

  func value(at now: Double, telemetry: Telemetry?, profile: DroneProfile, landing: Bool) -> Sticks {
    guard now >= time, now < expiry(profile), !landing, FlightGuardCore.eligible(profile),
      let telemetry, (0...0.5).contains(now - telemetry.receivedAt), telemetry.flight == .flying,
      telemetry.motorsOn == true, telemetry.landingReason == nil, !telemetry.landingDemanded, !telemetry.batteryCritical,
      let percent = telemetry.batteryPercent, (0...100).contains(percent), percent > 20,
      [sticks.forward, sticks.turn, sticks.up, sticks.right].allSatisfy({ (-1...1).contains($0) })
    else { return .neutral }
    return sticks
  }
}
