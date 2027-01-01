/// Never show half a scan, including during a version change while choosing.
struct BlockDisplay {
  typealias Ticket = BlockLoader.Ticket
  let attach, detach: Set<Ticket>
  let shown: Set<Ticket>
  let detailed: Set<Int>

  init(draw: [Ticket], versions: [Int?], ready: Set<Ticket>, previous: Set<Ticket>) {
    var keep = Set<Int>(), next = Set<Ticket>()
    for (model, group) in Dictionary(grouping: draw, by: { $0.key.model }) {
      guard versions.indices.contains(model),
        group.allSatisfy({ versions[model] == $0.key.version && ready.contains($0) }) else { continue }
      next.formUnion(group)
      keep.insert(model)
    }
    shown = next
    detailed = keep
    attach = next.subtracting(previous)
    detach = previous.subtracting(next)
  }
}
