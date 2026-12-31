#if os(Linux) && DEBUG
import Foundation
import Glibc
import Testing
@testable import DroneKit

/// One connected loopback socket per channel. GATT notification chunks travel on a distinct port.
private actor Socket: Neo2BLE, Neo2UDP {
  private(set) var actions: [DUML.Action] = []
  var fd: Int32 = -1
  var task: Task<Void, Never>?

  func open() throws -> AsyncStream<Data> { try open(host: "127.0.0.1", port: 9004) }

  func open(host: String, port: UInt16) throws -> AsyncStream<Data> {
    guard host == "127.0.0.1", fd == -1 else { throw DroneFailure.refused("Loopback only") }
    fd = socket(AF_INET, Int32(SOCK_DGRAM.rawValue), 0)
    var address = sockaddr_in()
    address.sin_family = sa_family_t(AF_INET)
    address.sin_addr = in_addr(s_addr: in_addr_t(INADDR_LOOPBACK).bigEndian)
    address.sin_port = port.bigEndian
    let result = withUnsafePointer(to: &address) { pointer in
      pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
        Glibc.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
      }
    }
    guard result == 0 else { throw DroneFailure.notConnected }
    let (stream, output) = AsyncStream.makeStream(of: Data.self, bufferingPolicy: .bufferingNewest(256))
    task = Task {
      var buffer = Bytes(repeating: 0, count: 2048)
      while !Task.isCancelled {
        let n = recv(fd, &buffer, 2048, Int32(MSG_DONTWAIT))
        if n > 0 { output.yield(Data(buffer.prefix(n))) }
        else { try? await Task.sleep(for: .milliseconds(2)) }
      }
      output.finish()
    }
    return stream
  }

  func join(ssid: String, passphrase: String) throws {
    guard ssid == "Simulated", passphrase == "loopback" else { throw DroneFailure.notConnected }
  }

  func write(_ message: Data) throws { try send(message) }

  func send(_ data: Data, submission: Neo2Submission) throws {
    try submission.submit { try send(data) }
  }

  func send(_ data: Data) throws {
    let n = data.withUnsafeBytes { Glibc.send(fd, $0.baseAddress, $0.count, 0) }
    if n != data.count { throw DroneFailure.notConnected }
    // Capture actual socket submission. Polling the latest decision can miss a single tick.
    // The QoS suffix is a forwarded DUML action (13 bytes of framing, 14 bytes for
    // the inner action and 22 routing bytes). Validate both CRCs and both headers.
    if data.count >= 59, data[6] == 4, data.suffix(51).prefix(2).elementsEqual([49, 0]),
      let outer = DUML.decode(Bytes(data.suffix(49))),
      outer.from == 0x3b, outer.to == 0xe9, outer.set == 0x51, outer.id == 1,
      let packet = DUML.decode(Bytes(outer.body.dropLast(22))),
      let byte = packet.body.first, let action = DUML.Action(rawValue: byte),
      packet == .action(action, packet.seq) {
      actions.append(action)
    }
  }

  func close() {
    task?.cancel()
    if fd >= 0 { _ = Glibc.close(fd); fd = -1 }
  }
}

private let scenario = ProcessInfo.processInfo.environment["NEO2_LOOPBACK"]

private actor Reports {
  var links: [DroneEvent.Link] = []
  var video: VideoUnit?
  var telemetry: Telemetry?
  private var z = 0.0
  private var fix: PoseEstimate?
  var moved = false
  var recorded = false
  var critical = false
  var landed = false
  var tookOff = false

  func consume(_ event: DroneEvent, guard pilot: FlightGuard) async {
    switch event {
    case .link(let link): links.append(link)
    case .video(let unit):
      if unit.keyframe && unit.annexB.count > 100 {
        video = unit
        // The replay chart has no visual odometry. Freeze one synthetic answer
        // per actual picture and follow the straight, zero-yaw simulated flight.
        if let sample = telemetry {
          fix = PoseEstimate(time: unit.receivedAt, state: .locked,
            body: Pose(position: SIMD3(0, sample.height ?? 0, z), rotation: SIMD4(0, 0, 0, 1)),
            error: 0.02, confidence: 1)
        }
      }
    case .telemetry(let sample):
      if let old = telemetry, let vz = old.velocity?.z,
        (0...0.5).contains(sample.receivedAt - old.receivedAt) {
        z += vz * (sample.receivedAt - old.receivedAt)
      }
      telemetry = sample
      if sample.flight == .flying { tookOff = true }
      if sample.flight == .grounded && tookOff { landed = true }
      if sample.flight == .flying { landed = false }
      if (sample.velocity?.z ?? 0) < -0.1 { moved = true }
      if sample.recording == true { recorded = true }
      if sample.batteryCritical { critical = true }
      await pilot.observe(sample)
    }
  }

  func until(_ predicate: @Sendable (isolated Reports) -> Bool, seconds: Double = 8) async throws {
    let end = ProcessInfo.processInfo.systemUptime + seconds
    while !predicate(self) {
      if ProcessInfo.processInfo.systemUptime >= end {
        print("Timed out", links, "flight", String(describing: telemetry?.flight),
          "video", video != nil, "motion", moved, "recording", recorded)
        throw DroneFailure.timedOut
      }
      try await Task.sleep(for: .milliseconds(20))
    }
  }

  func feed(_ pilot: FlightGuard) async {
    while !Task.isCancelled {
      if let sample = telemetry, let video, let pose = fix {
        let wish = FlightWish(phase: sample.flight == .flying ? .explore : .hover,
          velocity: SIMD3(0, 0, -0.35), gimbalPitch: -Double.pi / 18)
        await pilot.update(wish: wish, pose: pose, pictureAt: video.receivedAt, space: Corridor(seen: video.receivedAt), returnBudget: .seconds(5))
      }
      try? await Task.sleep(for: .milliseconds(30))
    }
  }
}

@Test(.enabled(if: scenario != nil))
func isolatedNeoFlight() async throws {
  let radio = Socket()
  let aircraft = Neo2Drone(loopbackBLE: Socket(), loopbackUDP: radio)
  let controls = MissionControls(aircraftCeiling: 10, legalCeiling: 10, tieError: 0)
  let pilot = FlightGuard(drone: aircraft, controls: controls)
  #expect(await pilot.readyForTakeOff == false)
  let draft = testDraft()
  let preview = try #require(await pilot.previewMission(draft))
  _ = try #require(await pilot.confirmByPersonPress(preview, current: draft, using: controls))
  let events = await aircraft.connect()
  let reports = Reports()
  let observer = Task { for await event in events { await reports.consume(event, guard: pilot) } }
  let mission = Task { await reports.feed(pilot) }
  defer { observer.cancel(); mission.cancel() }
  // Require actual evidence within the same setup deadline, even on a reordered stream.
  let deadline = ContinuousClock.now + .seconds(8)
  while !(await pilot.readyForTakeOff) {
    guard ContinuousClock.now < deadline else { throw DroneFailure.timedOut }
    try await Task.sleep(for: .milliseconds(10))
  }
  #expect(await reports.video != nil)
  #expect(await reports.telemetry?.flight == .grounded)
  #expect(await reports.links.contains(.confirmOnDrone))
  #expect(await reports.links.contains(.ready))
  try await pilot.takeOff()
  try await reports.until { $0.tookOff && $0.moved && ($0.telemetry?.gimbalPitch ?? 0) < -0.1 }
  await #expect(throws: DroneFailure.self) { try await aircraft.disconnect() }
  try await pilot.setRecording(true)
  try await reports.until { $0.recorded }
  if scenario == "battery" {
    try await reports.until { $0.critical }
  } else if scenario == "suspend" {
    // Stop this entire Linux test process, including both watchdogs. The jail harness resumes it.
    _ = Glibc.raise(SIGSTOP)
    await pilot.stop()
  } else if scenario == "reconnect" {
    try await reports.until({ $0.links.filter { $0 == .ready }.count >= 2 }, seconds: 14)
    await #expect(throws: DroneFailure.self) { try await aircraft.takeOff() }
  } else {
    if scenario == "ground" {
      try await Task.sleep(for: .milliseconds(400))
      #expect(await pilot.decision?.landed == false)
      await #expect(throws: DroneFailure.self) { try await aircraft.disconnect() }
    }
    if scenario == "frozen" { try await Task.sleep(for: .seconds(7)) }
    try await pilot.setRecording(false)
    try await reports.until { $0.telemetry?.recording == false }
    await pilot.stop()
  }
  try await reports.until { $0.landed }
  for _ in 0..<100 {
    if await pilot.decision?.landed == true { break }
    try await Task.sleep(for: .milliseconds(30))
  }
  #expect(await pilot.decision?.landed == true)
  let shouldForce = scenario == "stall" || scenario == "protected"
  let actions = await radio.actions
  #expect(actions.filter { $0 == .takeOff }.count == 1)
  #expect(actions.contains(.land))
  #expect(actions.contains(.forceLand) == shouldForce)
  #expect(actions.contains(.confirmLanding) == (scenario == "confirm"))
  try await aircraft.disconnect()
}

@Test func productionAdapterCannotBeArmed() async {
  let real = Neo2Drone(ble: Socket(), udp: Socket())
  #expect(!FlightGuardCore.eligible(real.profile))
  #expect(!real.profile.simulated)
  await #expect(throws: DroneFailure.refused("Take-off locked")) { try await real.takeOff() }
}
#endif
