import DroneKit
import DroneSimulated
import Foundation
import Synchronization
import Testing

@testable import DroneSupport

/// Flies in real time, because the app's own guard reads the phone's clock. `SIM_SECONDS` and
/// `SIM_HOMES` make it longer; `SIM_OUT` writes down what happened.
/// Home 102 is home 2 as a scan of itself, and with `SIM_SCAN` any home is the scan in that file.
/// `SIM_STEER` is what the person does on the way: "no", "pause:60:15", "home:170", "stop:90".
@Test func simulatedHomesCanBeFlown() async throws {
  let env = ProcessInfo.processInfo.environment
  let seconds = Double(env["SIM_SECONDS"] ?? "") ?? 12
  let homes = (env["SIM_HOMES"] ?? "0").split(separator: ",").compactMap { Int($0) }
  let steer = (env["SIM_STEER"] ?? "").split(separator: ",").map { $0.split(separator: ":") }
  func when(_ key: String, _ index: Int = 1) -> Double? {
    steer.first { $0[0] == key }.flatMap { $0.indices.contains(index) ? Double($0[index]) : nil }
  }
  let name = env["SIM_NAME"] ?? ""
  for home in homes {
    let prepared = Date()
    let ready = try rehearsal(home, file: env["SIM_SCAN"])
    let place = ready.place
    func note(_ text: String) { FileHandle.standardError.write(Data((text + "\n").utf8)) }
    note("prepared in \(Date().timeIntervalSince(prepared)) s, \(ready.cloud.points.count) points")
    note("room \(place.room.floor) \(place.room.ceiling) \(place.room.limits) \(place.launch)")
    let scan = try place.room.scan(launch: place.launch)
    let watched = Mutex<FlightGuard?>(nil)
    let mission = place.mission(flow: ready.flow) { drone, controls in
      let made = FlightGuard.app(drone: drone, controls: controls)
      watched.withLock { $0 = made }
      return made
    }
    let safety = try #require(watched.withLock { $0 })
    var lastReason = "", tries = 0, lastNote = 0.0
    var said = [String]()
    func say(_ text: String) {
      said.append(text)
      note(text)
    }
    let start = ProcessInfo.processInfo.systemUptime
    let clock = { ProcessInfo.processInfo.systemUptime - start }
    var last = MissionDisplay(flow: DroneFlow())
    var cloud = ready.cloud
    func draw(_ name: String) throws {
      guard let out = env["SIM_OUT"] else { return }
      let data = cloud.points.withUnsafeBytes { Data($0) }
      try data.write(to: URL(fileURLWithPath: out + "/cloud-\(home)\(name)-\(name).bin"))
    }
    try draw("start")
    await mission.connect()
    let limit = Task {
      try await Task.sleep(for: .seconds(seconds + 100))
      note("out of time")
      await mission.leave()
    }
    defer { limit.cancel() }
    var slid = false, placed = false, landed = false, came = false
    var paused = false, resumed = false, stopped = false
    var answered: String?
    var moved = 0.0, at: World?, deepest = Float.infinity
    for await shot in mission.displays {
      let now = shot.display
      if now.title != last.title { say("\(Int(clock())) \(now.title)") }
      last = now
      if let depth = now.depth, let frame = now.picture { cloud.add(depth, frame: frame) }
      if let p = now.body?.position {
        if let at { moved += sqrt(dot(p - at, p - at)) }
        at = p
        deepest = min(deepest, Float(p.z))
      }
      let reason = "\(String(describing: await safety.decision?.reason))"
      if Int(clock()) / 10 != Int(lastNote) / 10 {
        lastNote = clock()
        if Int(lastNote) / 10 == 3 { try draw("early") }
        note("\(Int(clock())) \(reason) \(now.progress.coverage) \(cloud.points.count) \(moved) \(at ?? .zero)")
      }
      if now.flow.stage.rawValue == "Landing", lastReason != "Landing" {
        say("\(clock()) \(reason)")
      }
      lastReason = now.flow.stage.rawValue
      if now.flow.stage == .place, !placed {
        placed = true
        try await mission.place(
          scan: scan, space: place.room.space, plan: FlightPlan(.room(place.room)))
      }
      if now.flow.stage == .ready, now.canLaunch, !slid, let area = now.area {
        slid = await mission.slide(1, shown: area)
        if !slid, tries == 0 { say("\(Int(clock())) refused \(String(describing: await safety.decision?.reason))") }
        tries += 1
      }
      if let offer = now.offer, offer.question.id != answered {
        answered = offer.question.id
        say("\(Int(clock())) ? \(offer.text)")
        _ = await mission.answer(
          MissionAnswer(questionID: offer.question.id, choice: steer.contains { $0[0] == "no" } ? .notNow : .scan),
          seen: offer.question.target.area, pictureMs: offer.door?.pictureMs)
      }
      if let clear = now.clear {
        say("\(Int(clock())) clear \(clear.id)")
        try await Task.sleep(for: .milliseconds(700))
        _ = await mission.clearToLand(clear, pressed: ProcessInfo.processInfo.systemUptime)
      }
      if let at = when("pause"), clock() > at, !paused {
        paused = true
        await mission.pause()
      }
      if let at = when("pause"), clock() > at + (when("pause", 2) ?? 10), !resumed {
        resumed = true
        await mission.carryOn()
      }
      if let at = when("stop"), clock() > at, !stopped {
        stopped = true
        mission.stop()
      }
      if clock() > min(seconds, when("home") ?? .infinity), !came {
        came = true
        say("\(Int(clock())) come home \(await mission.comeHome())")
      }
      if now.flow.stage == .swap { landed = true; break }
      if clock() > seconds + 90 { break }
    }
    mission.stop()
    try draw("end")
    let text =
      "home \(home) coverage \(last.progress.coverage) points \(cloud.points.count) moved \(moved) "
      + "battery \(last.flow.telemetry?.batteryPercent ?? -1) landed \(landed)\n"
      + said.joined(separator: "\n") + "\n\n"
    if let out = env["SIM_OUT"] {
      try text.write(toFile: out + "/home-\(home)\(name).txt", atomically: true, encoding: .utf8)
    } else { print(text) }
    #expect(slid)
    #expect(landed)
    // Long enough for both rooms, and nobody held it back: a yes takes it through the door.
    if seconds > 150, steer.isEmpty, let door = ready.place.world.doorway {
      #expect(deepest < Float(door.z) - 0.5)
    }
  }
}
