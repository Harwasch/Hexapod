import Foundation

/// Stable wire ids survive geometry replacement. When an ARKit anchor shrinks, the remote
/// viewer must remove its trailing batches. Replaying batches also serves new subscribers.
///
/// Order (diagnosis 3b): new and changed batches go first, oldest change first; the
/// round-robin replay of unchanged batches only fills the gaps, plus one turn after every
/// `replayEvery` changed sends so a viewer that joins mid-scan still fills in. A remove
/// waits until the batches that changed on the frame it arose (its likely replacement) have
/// been sent, and those jump the queue, so the viewer draws the replacement no later than
/// it drops the old triangles and never sees a hole.
public struct MeshSchedule: Sendable {
  public struct Batch: Sendable {
    public let anchor: UUID
    public let id: UInt32
    public let faces: Range<Int>
    public let kind: Packet.Kind
  }
  /// One anchor's face count and a token that changes whenever its geometry or pose does.
  public struct Anchor: Sendable, Equatable {
    public let count: Int
    public let version: Int
    public init(count: Int, version: Int) {
      self.count = count
      self.version = version
    }
  }

  private var parts: [UUID: [UInt32]] = [:]
  private var missing: [UUID: [UInt32]] = [:]
  private var versions: [UUID: Int] = [:]
  private var interrupted = false
  private var sent = Set<UInt32>()
  private var previewed = Set<UInt32>()
  private var retiring: [UInt32] = []
  private var serial: UInt32 = 0
  private var cursor = 0
  /// Changed or never-sent batch ids, oldest change first.
  private var pending: [UInt32] = []
  private var pendingSet = Set<UInt32>()
  /// Removes waiting for the changed batches they were raised with.
  private var held: [(removes: [UInt32], waitFor: Set<UInt32>)] = []
  private var changedRun = 0
  /// Fewest anchors that can vanish in one frame as a reset rather than merges.
  public static let burst = 4
  /// After this many consecutive changed sends, replay one unchanged batch.
  public static let replayEvery = 8
  public init() {}

  /// Batches still waiting to be sent because they changed. Bounded by the live batches.
  public var pendingCount: Int { pending.count }
  /// Removes not yet released.
  public var heldRemoves: Int { held.reduce(0) { $0 + $1.removes.count } }

  /// Counts only: a changed face count is the only change this caller can see.
  public mutating func next(_ counts: [UUID: Int], scanning: Bool = true)
    -> (removed: [UInt32], batch: Batch?)
  {
    next(anchors: counts.mapValues { Anchor(count: $0, version: $0) }, scanning: scanning)
  }

  /// Removes come only from ARKit dropping an anchor while the scan records (a merge).
  /// After Stop (`scanning` false) the stored mesh is final, so nothing is sent at all.
  /// Keep IDs across empty frames. Confirm a large merge on a stable follow-up
  /// frame with surviving anchors. A disjoint reset cannot confirm a merge.
  public mutating func next(anchors input: [UUID: Anchor], scanning: Bool = true)
    -> (removed: [UInt32], batch: Batch?)
  {
    guard scanning else { return ([], nil) }
    let (queue, lookup) = prepare(input)
    return detail(queue, lookup)
  }

  public struct Send: Sendable {
    public let coarse: Bool
    public let batches: [Batch]
    public let remove: UInt32?
  }

  /// Exactly one reliable message per admission, including delayed removes.
  /// Previewing does not satisfy a merge hold or clear a pending full update.
  public mutating func send(anchors: [UUID: Anchor], scanning: Bool = true) -> Send? {
    guard scanning else { return nil }
    if let id = retiring.popLast() {
      return Send(coarse: false, batches: [], remove: id)
    }
    let (queue, lookup) = prepare(anchors)
    guard !queue.isEmpty else { return nil }
    var fresh: [Batch] = []
    // Visit the first part of every anchor before extending a large anchor.
    for first in [true, false] {
      for batch in queue where batch.kind == .add && (batch.faces.lowerBound == 0) == first {
        fresh.append(batch)
        previewed.insert(batch.id)
        if fresh.count == 4 { break }
      }
      if fresh.count == 4 { break }
    }
    if !fresh.isEmpty { return Send(coarse: true, batches: fresh, remove: nil) }
    let (removed, batch) = detail(queue, lookup)
    retiring.append(contentsOf: removed)
    guard let batch else { return nil }
    return Send(coarse: false, batches: [batch], remove: nil)
  }

  private mutating func prepare(_ input: [UUID: Anchor]) -> ([Batch], [UInt32: Int]) {
    let anchors = input.filter { $0.value.count > 0 }
    guard !anchors.isEmpty else {
      interrupted = true
      return ([], [:])
    }
    for id in anchors.keys where missing[id] != nil {
      parts[id] = missing.removeValue(forKey: id)
    }
    var removed: [UInt32] = []
    let gone = parts.keys.filter { anchors[$0] == nil }
    let wholesale = gone.count >= Self.burst && gone.count * 2 > parts.count
    let reset = !parts.isEmpty && gone.count == parts.count
      && (interrupted || gone.count >= Self.burst || !missing.isEmpty)
    interrupted = false
    if reset {
      sent.removeAll()
      previewed.removeAll()
      missing.removeAll()
      parts.removeAll()
      versions.removeAll()
      pending.removeAll()
      pendingSet.removeAll()
      held.removeAll()
    } else if gone.isEmpty {
      removed = missing.values.flatMap { $0 }
      for id in missing.keys { versions[id] = nil }
      missing.removeAll()
    } else {
      for id in gone {
        let keys = parts.removeValue(forKey: id) ?? []
        if wholesale { missing[id] = keys } else {
          removed += keys
          versions[id] = nil
        }
      }
    }
    // 300 unshared triangles occupy 12,622 bytes including header and indices.
    var queue: [Batch] = []
    var lookup: [UInt32: Int] = [:]
    // The likely replacement of anything removed now: what changed on this frame.
    var changedNow = Set<UInt32>()
    for id in anchors.keys.sorted(by: { $0.uuidString < $1.uuidString }) {
      let anchor = anchors[id]!
      let count = anchor.count
      var keys = parts[id] ?? []
      let batches = (count + 299) / 300
      while !wholesale && keys.count > batches { removed.append(keys.removeLast()) }
      while keys.count < batches {
        serial &+= 1
        keys.append(serial)
      }
      parts[id] = keys
      let changed = versions[id] != anchor.version
      versions[id] = anchor.version
      for (i, key) in keys.prefix(batches).enumerated() {
        if changed || !sent.contains(key) {
          changedNow.insert(key)
          if pendingSet.insert(key).inserted { pending.append(key) }
        }
        lookup[key] = queue.count
        queue.append(
          Batch(
            anchor: id, id: key, faces: i * 300..<min(count, i * 300 + 300),
            kind: sent.contains(key) || previewed.contains(key) ? .update : .add))
      }
    }
    // Drop pending ids that no longer exist (trimmed, removed or parked as missing).
    if pending.contains(where: { lookup[$0] == nil }) {
      pending.removeAll { lookup[$0] == nil }
      pendingSet = Set(pending)
    }
    // Many allocated batches have never crossed the wire. Removing them
    // can turn one small merge into a false burst at the worker.
    removed.removeAll { !sent.contains($0) && !previewed.contains($0) }
    if !removed.isEmpty { held.append((removed, changedNow.intersection(pendingSet))) }

    return (queue, lookup)
  }

  private mutating func detail(_ queue: [Batch], _ lookup: [UInt32: Int])
    -> (removed: [UInt32], batch: Batch?)
  {
    guard !queue.isEmpty else { return ([], nil) }
    var batch: Batch?
    let replayTurn = previewed.isEmpty && changedRun >= Self.replayEvery && queue.count > pending.count
    // A replacement that a remove waits for jumps the backlog of other changes.
    var urgent: UInt32?
    for hold in held where urgent == nil {
      urgent = hold.waitFor.sorted().first { pendingSet.contains($0) }
    }
    if let first = urgent ?? pending.first, !replayTurn || urgent != nil {
      batch = queue[lookup[first]!]
      if first == pending.first { pending.removeFirst() } else { pending.removeAll { $0 == first } }
      pendingSet.remove(first)
      changedRun += 1
    } else if !queue.isEmpty {
      // Round-robin over unchanged batches; a changed one only if nothing else exists.
      cursor %= queue.count
      for _ in 0..<queue.count {
        let candidate = queue[cursor]
        cursor = (cursor + 1) % queue.count
        if !pendingSet.contains(candidate.id) || queue.count == pending.count {
          batch = candidate
          break
        }
      }
      changedRun = 0
      if let id = batch?.id, pendingSet.remove(id) != nil { pending.removeAll { $0 == id } }
    }
    if let batch {
      sent.insert(batch.id)
      previewed.remove(batch.id)
    }

    // Release every hold whose replacements have now been sent (or no longer exist).
    var released: [UInt32] = []
    var index = 0
    while index < held.count {
      // Sent once since the remove arose, or gone: that replacement no longer blocks it.
      held[index].waitFor = held[index].waitFor.filter { $0 != batch?.id && lookup[$0] != nil }
      if held[index].waitFor.isEmpty {
        released += held[index].removes
        held.remove(at: index)
      } else {
        index += 1
      }
    }
    released.removeAll { !sent.contains($0) && !previewed.contains($0) }
    previewed.subtract(released)
    sent.subtract(released)
    return (released, batch)
  }
}
