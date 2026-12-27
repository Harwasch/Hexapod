// Simulated 19 × 5 patches of a continuous wall. Both passes use the same
// vertex buffers and stable IDs. No ARKit, network, or archive required.
import Foundation

@main
enum InstantRoom {
  static func wall(_ id: UInt32, kind: Packet.Kind, tick: Int) -> Packet {
    var packet = Packet(kind, ms: UInt64(tick * 100))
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

  static func trace(progressive: Bool) throws -> [[String: Any]] {
    let anchors = Dictionary(
      uniqueKeysWithValues: (1...95).map { i in
        let key = UUID(uuidString: String(format: "00000000-0000-0000-0000-%012d", i))!
        return (key, MeshSchedule.Anchor(count: 300, version: 1))
      })
    var schedule = MeshSchedule()
    var full = Set<UInt32>()
    var messages: [[String: Any]] = []
    while full.count < anchors.count {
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
        let packet = wall(batch.id, kind: batch.kind, tick: messages.count)
        if !coarse { full.insert(batch.id) }
        bytes.append(try (coarse ? packet.coarseMesh() : packet).encode())
      }
      precondition(!bytes.isEmpty && bytes.count < 15 * 1024 && messages.count < 200)
      messages.append(["preview": coarse, "body": bytes.base64EncodedString()])
    }
    return messages
  }

  static func main() throws {
    let traces = try ["before": trace(progressive: false), "after": trace(progressive: true)]
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: traces))
  }
}
