import DroneKit
import Foundation
import LiveLink

struct PreviewBudget: Sendable {
  private var previous = -Double.infinity
  private var lastFrame = -Double.infinity
  private var weakUntil = -Double.infinity

  // Count the whole JSON message, including base64 expansion. Never bank unused seconds.
  /// `last`: the one picture from the ground, which may be a few seconds old.
  mutating func reserve(
    bytes: Int, frame: Double, now: Double, weak: Bool, last: Bool = false
  ) -> Bool {
    guard now >= previous,
      last ? (0...6).contains(now - frame) : DroneFlow.fresh(frame, at: now) && frame > lastFrame
    else { return false }
    if weak { weakUntil = now + 3 }
    let slow = now < weakUntil
    guard (1...(slow ? 75_000 : 150_000)).contains(bytes), now - previous >= (slow ? 3 : 1)
    else { return false }
    previous = now
    lastFrame = max(lastFrame, frame)
    return true
  }
}

struct PreviewStart: Encodable, Sendable {
  let scanId: UUID
  let spinScanId: UUID?
  let name: String
  let simulated: Bool
}

struct PreviewPacket: Encodable, Sendable {
  struct Point: Encodable, Sendable {
    let deviceMs: Int
    let body: [Double]
  }
  /// Four seconds of positions at up to 60 a second.
  static let reach = 240
  /// As many points of the way ahead as the server takes.
  static let farthest = 12
  let sensorId: UUID
  let sequence, leg, capturedMs, deviceMs: Int
  let batteryPercent: Double?
  let flight: Telemetry.Flight
  let tracking: PoseEstimate.State
  var body, camera: [Double]?
  var path: [Point]?
  var ahead: [[Double]]?
  var secondsLeft: Int?
  var previewBase64: Data?

  static func make(
    sensorID: UUID, sequence: Int, leg: Int, epoch: Double,
    frame: CameraFrame, telemetry: Telemetry, pose: PoseEstimate, depth: DepthView?,
    jpeg: Data?, weak: Bool, path: [FlightSample] = [], ahead: WayAhead? = nil,
    since: Int = -1
  ) -> Data? {
    guard (0...255).contains(leg), (0...Int(Int32.max)).contains(sequence),
      (0...9e12).contains(epoch), (0...9e12).contains(frame.time), frame.usable,
      pose.time == frame.time, abs(telemetry.receivedAt - frame.time) <= 0.5,
      telemetry.batteryPercent.map({ (0...100).contains($0) }) ?? true
    else { return nil }
    let ms = Int(frame.time * 1000)
    var packet = Self(
      sensorId: sensorID, sequence: sequence, leg: leg, capturedMs: Int(epoch * 1000),
      deviceMs: ms, batteryPercent: telemetry.batteryPercent, flight: telemetry.flight,
      tracking: pose.state)
    if pose.state == .locked {
      guard let body = pose.body, let camera = pose.camera, body.sound, camera.sound,
        let d = depth, d.usable, d.time == frame.time, d.camera == camera, d.lens == frame.lens,
        let jpeg, jpeg.count <= 110_000, jpeg.starts(with: [255, 216]),
        jpeg.suffix(2) == Data([255, 217])
      else { return nil }
      let stride = max(1, max((d.width + 159) / 160, (d.height + 119) / 120) * (weak ? 2 : 1))
      var grid = Packet(.depth, ms: UInt64(ms))
      let width = max(1, d.width / stride)
      let height = max(1, d.height / stride)
      grid.width = UInt16(width)
      grid.height = UInt16(height)
      for y in 0..<height {
        let row = (2 * y + 1) * d.height / (2 * height) * d.width
        for x in 0..<width {
          let metres = d.metres[row + (2 * x + 1) * d.width / (2 * width)]
          grid.indices.append((0.15...10).contains(metres) ? UInt16((metres * 1000).rounded()) : 0)
        }
      }
      let k = frame.lens
      let timing = PreviewTiming(
        ms: UInt64(ms), fx: Float(k.fx), fy: Float(k.fy),
        cx: Float(k.cx), cy: Float(k.cy), width: 1, height: 1)
      func rigid(_ p: Pose) -> [Double] {
        [
          p.position.x, p.position.y, p.position.z, p.rotation.x, p.rotation.y, p.rotation.z,
          p.rotation.w,
        ]
      }
      packet.body = rigid(body)
      // Five a second are enough to draw the way. Older than the last picture that arrived is
      // already drawn, and the server takes at most four seconds.
      var points = [Point]()
      for sample in path.reversed() {
        let at = Int((sample.time * 1000).rounded(.down))
        guard at > since, ms - at <= 4000, points.count < 20 else { break }
        guard (points.last?.deviceMs ?? ms) - at >= 200, sample.leg == leg, sample.body.sound
        else { continue }
        points.append(
          Point(deviceMs: at, body: rigid(sample.body).map { ($0 * 1e5).rounded() / 1e5 }))
      }
      packet.path = points.isEmpty ? nil : points.reversed()
      packet.camera = rigid(camera)
      if let ahead, telemetry.flight == .flying {
        let way = ahead.points.prefix(farthest).map { p in
          [p.x, p.y, p.z].map { ($0 * 1e3).rounded() / 1e3 }
        }
        packet.ahead = way.isEmpty ? nil : way
        packet.secondsLeft = ahead.secondsLeft.map { Int(min(7200, max(0, $0))) }
      }
      guard
        let patch = PlaceFrame(
          pose: rigid(camera).map(Float.init), timing: timing, depth: grid, jpeg: jpeg)
      else { return nil }
      packet.previewBase64 = patch.patch
    }
    let encoder = JSONEncoder()
    encoder.outputFormatting = .withoutEscapingSlashes
    return try? encoder.encode(packet)
  }
}

/// Retain across swaps. A slow or failed post loses its picture, never stalls piloting.
actor PreviewSender: DronePreview {
  typealias JPEG = @Sendable (CameraFrame, Int) -> Data?
  private let start: PreviewStart
  private let transport: any MissionWire
  private let jpeg: JPEG
  private let weak: @Sendable () -> Bool
  private var budget = PreviewBudget()
  private var sensorID: UUID?
  private var sequence = 0
  private var busy = false
  /// The last picture the server surely has.
  private var arrived = -1
  private var slowUntil = 0.0
  private var published: FlightBoard?
  /// In order: how a yes ended comes after the yes.
  private var outcomes = [(answer: WebAnswer, until: Double)]()
  /// Doors the server shows, with the picture it took just before. Any other stays on the phone.
  private var offered = Set<String>()
  private var heard = Set<String>()
  private var tries = 0
  private var telling: Task<Void, Never>?
  init(
    start: PreviewStart, transport: any MissionWire,
    weak: @escaping @Sendable () -> Bool, jpeg: @escaping JPEG
  ) {
    self.start = start
    self.transport = transport
    self.weak = weak
    self.jpeg = jpeg
  }
  private var address: String { "/mission/" + start.scanId.uuidString.lowercased() }

  /// The phone's own decision, sent for the web to show. The server's reply is not read: whoever it
  /// thinks was first, the phone has already acted.
  func decided(_ answer: WebAnswer) async {
    guard answer.pictureMs == nil || offered.contains(answer.questionId) else { return }
    if outcomes.isEmpty { tries = 0 }
    outcomes.append((answer, ProcessInfo.processInfo.systemUptime + 30))
    await tell()
  }

  /// Once at once, then with the next pictures, and never after the question's own half minute. How
  /// a yes ended is worth telling through the landing too.
  private func tell() async {
    if let telling { return await telling.value }
    let task = Task { await deliver() }
    telling = task
    await task.value
    telling = nil
  }

  private func deliver() async {
    while let (answer, until) = outcomes.first {
      let ending = answer.passage != nil
      if ending && !heard.contains(answer.questionId) {
        outcomes.removeFirst()
        continue
      }
      tries += 1
      let sent: Data? =
        if let body = try? JSONEncoder().encode(answer) {
          try? await transport.send("POST", path: address + "/answer", body: body, seconds: 3)
        } else { nil }
      guard outcomes.first?.answer == answer else { return }
      if sent != nil { heard.insert(answer.questionId) }
      guard
        sent != nil || tries >= (ending ? 12 : 4)
          || (!ending && ProcessInfo.processInfo.systemUptime >= until)
      else { return }
      outcomes.removeFirst()
      tries = 0
    }
  }

  func landed(frame: CameraFrame, pose: PoseEstimate, telemetry: Telemetry, leg: Int) async {
    guard let sensorID, telemetry.flight == .grounded else { return }
    let give = ProcessInfo.processInfo.systemUptime + 5
    while ProcessInfo.processInfo.systemUptime < give {
      let now = ProcessInfo.processInfo.systemUptime
      // No picture: where it stands and that it stands is all there is to say.
      if !busy,
        let body = PreviewPacket.make(
          sensorID: sensorID, sequence: sequence, leg: leg,
          epoch: Date().timeIntervalSince1970 - (now - frame.time), frame: frame,
          telemetry: telemetry, pose: PoseEstimate(time: frame.time, state: .lost), depth: nil,
          jpeg: nil, weak: weak()),
        budget.reserve(bytes: body.count, frame: frame.time, now: now, weak: weak(), last: true)
      {
        sequence += 1
        _ = try? await transport.send("POST", path: "/drone/versions", body: body, seconds: 3)
        break
      }
      try? await Task.sleep(for: .milliseconds(200))
    }
    for _ in 0..<3 where !outcomes.isEmpty {
      await tell()
      if !outcomes.isEmpty { try? await Task.sleep(for: .seconds(1)) }
    }
  }

  func send(
    frame: CameraFrame, depth: DepthView?, pose: PoseEstimate, telemetry: Telemetry, leg: Int,
    path: [FlightSample], ahead: WayAhead?, board: FlightBoard?
  ) async -> WebAnswer? {
    outcomes.removeAll {
      $0.answer.leg != leg || (telemetry.flight != .flying && $0.answer.passage == nil)
    }
    guard !busy else { return nil }
    busy = true
    defer { busy = false }
    let begin = ProcessInfo.processInfo.systemUptime
    var taken: Int?
    guard DroneFlow.fresh(frame.time, at: begin) else { return nil }
    do {
      if sensorID == nil {
        struct Reply: Decodable { let sensorId: UUID }
        let response = try await transport.send(
          "POST", path: "/drone", body: JSONEncoder().encode(start), seconds: 3)
        sensorID = try JSONDecoder().decode(Reply.self, from: response).sensorId
      }
      let slow = weak() || begin < slowUntil
      let image = pose.state == .locked ? jpeg(frame, slow ? 40_000 : 72_000) : nil
      let now = ProcessInfo.processInfo.systemUptime
      guard let sensorID,
        let body = PreviewPacket.make(
          sensorID: sensorID, sequence: sequence, leg: leg,
          epoch: Date().timeIntervalSince1970 - (now - frame.time), frame: frame,
          telemetry: telemetry,
          pose: pose, depth: depth, jpeg: image, weak: slow, path: path,
          ahead: ahead, since: arrived),
        budget.reserve(bytes: body.count, frame: frame.time, now: now, weak: slow)
      else { return nil }
      sequence += 1
      _ = try await transport.send("POST", path: "/drone/versions", body: body, seconds: 3)
      if image != nil { arrived = Int(frame.time * 1000) }
      if ProcessInfo.processInfo.systemUptime - begin > 1 { slowUntil = now + 10 }
      taken = image == nil ? nil : Int(frame.time * 1000)
    } catch {
      slowUntil = begin + 10
      return nil
    }
    // The server ties the map to the picture it just took. Its reply carries a tap from the web.
    if outcomes.contains(where: { $0.answer.passage != nil }) { await tell() }
    guard var board, pose.state == .locked, telemetry.flight == .flying else { return nil }
    if let q = board.question, let ms = q.pictureMs, !offered.contains(q.id), ms != taken {
      board.question = nil
    }
    guard board.question != nil || board != published else { return nil }
    // The server takes an answer only while it still shows the question, so that goes first. If it
    // never gets through, the next map simply no longer asks.
    func deciding() -> Bool { outcomes.contains { $0.answer.passage == nil } }
    if deciding() { await tell() }
    guard !deciding() else { return nil }
    let plain = board
    board.leg = leg
    board.sequence = sequence - 1
    guard let body = try? JSONEncoder().encode(board),
      let data = try? await transport.send(
        "PUT", path: address, body: body, seconds: 3)
    else {
      // It may have arrived all the same. The next map settles what the server shows.
      published = nil
      return nil
    }
    published = plain
    if let q = plain.question, q.pictureMs != nil { offered.insert(q.id) }
    let answer = try? JSONDecoder().decode(WebAnswer.Board.self, from: data).answer
    return answer?.leg == leg ? answer : nil
  }
}
