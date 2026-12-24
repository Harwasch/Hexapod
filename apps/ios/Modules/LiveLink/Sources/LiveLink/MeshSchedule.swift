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
  private var missing: [UUID: [UInt32]] = [:]
  private var interrupted = false
  private var sent = Set<UInt32>()
  private var serial: UInt32 = 0
  private var cursor = 0
  /// Fewest anchors that can vanish in one frame as a reset rather than merges.
  public static let burst = 4
  public init() {}

  /// Removes come only from ARKit dropping an anchor while the scan records (a merge).
  /// After Stop (`scanning` false) the stored mesh is final, so nothing is sent at all.
  /// Keep IDs across empty frames. Confirm a large merge on a stable follow-up
  /// frame with surviving anchors. A disjoint reset cannot confirm a merge.
  public mutating func next(_ counts: [UUID: Int], scanning: Bool = true)
    -> (removed: [UInt32], batch: Batch?)
  {
    guard scanning else { return ([], nil) }
    let counts = counts.filter { $0.value > 0 }
    guard !counts.isEmpty else {
      interrupted = true
      return ([], nil)
    }
    for id in counts.keys where missing[id] != nil {
      parts[id] = missing.removeValue(forKey: id)
    }
    var removed: [UInt32] = []
    let gone = parts.keys.filter { counts[$0] == nil }
    let wholesale = gone.count >= Self.burst && gone.count * 2 > parts.count
    let reset = !parts.isEmpty && gone.count == parts.count
      && (interrupted || gone.count >= Self.burst || !missing.isEmpty)
    interrupted = false
    if reset {
      sent.removeAll()
      missing.removeAll()
      parts.removeAll()
    } else if gone.isEmpty {
      removed = missing.values.flatMap { $0 }
      missing.removeAll()
    } else {
      for id in gone {
        let keys = parts.removeValue(forKey: id) ?? []
        if wholesale { missing[id] = keys } else { removed += keys }
      }
    }
    // 300 unshared triangles occupy 12,622 bytes including header and indices.
    var queue: [Batch] = []
    for id in counts.keys.sorted(by: { $0.uuidString < $1.uuidString }) {
      let count = counts[id] ?? 0
      var keys = parts[id] ?? []
      let batches = (count + 299) / 300
      while !wholesale && keys.count > batches { removed.append(keys.removeLast()) }
      while keys.count < batches {
        serial &+= 1
        keys.append(serial)
      }
      parts[id] = keys
      for (i, key) in keys.prefix(batches).enumerated() {
        queue.append(
          Batch(
            anchor: id, id: key, faces: i * 300..<min(count, i * 300 + 300),
            kind: sent.contains(key) ? .update : .add))
      }
    }
    // Many allocated batches have never crossed the wire. Removing them
    // can turn one small merge into a false burst at the worker.
    removed.removeAll { !sent.contains($0) }
    sent.subtract(removed)
    guard !queue.isEmpty else { return (removed, nil) }
    cursor %= queue.count
    let batch = queue[cursor]
    cursor += 1
    sent.insert(batch.id)
    return (removed, batch)
  }
}
