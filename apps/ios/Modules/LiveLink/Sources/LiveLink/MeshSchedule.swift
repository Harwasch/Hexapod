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
  /// Fewest anchors that can vanish in one frame as a reset rather than merges.
  public static let burst = 4
  public init() {}

  /// Removes come only from ARKit dropping an anchor while the scan records (a merge).
  /// After Stop (`scanning` false) the stored mesh is final, so nothing is sent at all.
  /// A frame that loses every anchor, or most of them at once, is a reset or re-run
  /// session, not a merge: those anchors are forgotten without a remove.
  public mutating func next(_ counts: [UUID: Int], scanning: Bool = true)
    -> (removed: [UInt32], batch: Batch?)
  {
    guard scanning else { return ([], nil) }
    var removed: [UInt32] = []
    let gone = parts.keys.filter { counts[$0] == nil }
    let wholesale = counts.isEmpty || (gone.count >= Self.burst && gone.count * 2 > parts.count)
    for id in gone {
      let keys = parts.removeValue(forKey: id) ?? []
      if wholesale { sent.subtract(keys) } else { removed += keys }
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
