// Simulated 19 × 5 patches of a continuous wall. Both passes use the same
// vertex buffers and stable IDs. No ARKit, network, or archive required.
import Foundation

@main
enum InstantRoom {
  static func wall(_ id: UInt32, kind: Packet.Kind, ms: UInt64) -> Packet {
    var packet = Packet(kind, ms: ms)
    packet.anchor = id
    let col = Int(id - 1) % 19
    let row = Int(id - 1) / 19
    for y in 0...10 {
      for x in 0...15 {
        let u = Float(col * 15 + x) / 75 - 1.9
        let v = Float(row * 10 + y) / 50 - 0.5
        packet.values += [u, v, -4]
        if x < 15 && y < 10 {
          let i = UInt16(y * 16 + x)
          packet.indices += [i, i + 1, i + 16, i + 1, i + 17, i + 16]
        }
      }
    }
    return packet
  }

  static func trace(progressive: Bool, adaptive: Bool = false) throws -> [String: Any] {
    let anchors = Dictionary(
      uniqueKeysWithValues: (1...95).map { i in
        let key = UUID(uuidString: String(format: "00000000-0000-0000-0000-%012d", i))!
        return (key, MeshSchedule.Anchor(count: 300, version: 1))
      })
    var schedule = MeshSchedule()
    var full = Set<UInt32>()
    var messages: [[String: Any]] = []
    var gate = PreviewAdmission()
    var rate = MeshRate(enabled: adaptive)
    var poses: [Double] = []
    var receipts: [(due: UInt64, latest: UInt64)] = []
    // Fast simulated link. A 400 ms worker batch plus 150 ms each way.
    let transit: UInt64 = CommandLine.arguments.contains("--loopback") ? 0 : 150
    for tick in 0..<600 {
      let time = Double(tick) / 30
      let ms = UInt64((time * 1000).rounded())
      if tick % 30 == 0 { rate.viewerPing(at: ms) }
      if let batch = receipts.first, ms >= batch.due {
        let state = #"{"op":"upsert","element":{"id":"mesh:room:1","deviceMs":\#(batch.latest)}}"#
        rate.workerState(Data(state.utf8), sensor: "room")
        receipts.removeFirst()
      }
      gate.request(.stream(.scan))
      guard let plan = gate.take(at: time, recording: true, meshHz: rate.admission(at: ms)) else { continue }
      precondition(poses.count == tick)
      poses.append(time * 1000)
      guard plan.mesh else { continue }
      let batches: [MeshSchedule.Batch]
      let coarse: Bool
      if progressive {
        let send = schedule.send(anchors: anchors)!
        batches = send.batches
        coarse = send.coarse
      } else {
        // The full-only path includes the existing late-join replay turns.
        batches = [schedule.next(anchors: anchors).batch!]
        coarse = false
      }
      var bytes = Data()
      for batch in batches {
        let packet = wall(batch.id, kind: batch.kind, ms: ms)
        if !coarse { full.insert(batch.id) }
        bytes.append(try (coarse ? packet.coarseMesh() : packet).encode())
      }
      precondition(!bytes.isEmpty && bytes.count < 15 * 1024 && messages.count < 200)
      messages.append(["preview": coarse, "body": bytes.base64EncodedString(), "sent": time * 1000])
      rate.beginReliable()
      rate.finishReliable(elapsed: .milliseconds(1), mesh: true)
      if !coarse {
        if let batch = receipts.last, ms + 2 * transit <= batch.due {
          receipts[receipts.count - 1].latest = ms
        } else {
          receipts.append((ms + 400 + 2 * transit, ms))
        }
      }
      if full.count == anchors.count { break }
    }
    precondition(full.count == anchors.count)
    if progressive { precondition(messages.count == 119) }
    return ["messages": messages, "poses": poses]
  }

  static func main() throws {
    let adaptive = CommandLine.arguments.contains("--adaptive")
    let traces = try ["before": trace(progressive: adaptive),
      "after": trace(progressive: true, adaptive: adaptive)]
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: traces))
  }
}
