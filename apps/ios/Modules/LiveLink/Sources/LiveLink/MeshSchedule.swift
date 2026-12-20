import Foundation

/// Stable wire ids survive geometry replacement. When an ARKit anchor shrinks, the remote
/// viewer must remove its trailing batches. Replaying batches also serves new subscribers.
public struct MeshSchedule: Sendable {
  public struct Batch: Sendable {
    public let anchor: UUID
    public let id: UInt32
    public let faces: Range<Int>
    public let kind: Packet.Kind
  }

  private var parts: [UUID: [UInt32]] = [:]
  private var sent = Set<UInt32>()
  private var serial: UInt32 = 0
  private var cursor = 0
  public init() {}

  public mutating func next(_ counts: [UUID: Int]) -> (removed: [UInt32], batch: Batch?) {
    var removed: [UInt32] = []
    for id in Array(parts.keys) where counts[id] == nil {
      removed += parts.removeValue(forKey: id) ?? []
    }
    // 300 unshared triangles occupy 12,622 bytes including header and indices.
    var queue: [Batch] = []
    for id in counts.keys.sorted(by: { $0.uuidString < $1.uuidString }) {
      let count = counts[id] ?? 0
      var keys = parts[id] ?? []
      let batches = (count + 299) / 300
      while keys.count > batches { removed.append(keys.removeLast()) }
      while keys.count < batches {
        serial &+= 1
        keys.append(serial)
      }
      parts[id] = keys
      for (i, key) in keys.enumerated() {
        queue.append(
          Batch(
            anchor: id, id: key, faces: i * 300..<min(count, i * 300 + 300),
            kind: sent.contains(key) ? .update : .add))
      }
    }
    sent.subtract(removed)
    guard !queue.isEmpty else { return (removed, nil) }
    cursor %= queue.count
    let batch = queue[cursor]
    cursor += 1
    sent.insert(batch.id)
    return (removed, batch)
  }
}
