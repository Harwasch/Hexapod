import Foundation

extension BlockLoader {
  struct Plan {
    var want = [Key]()
    var draw = [Key]()
    var spare: Int
  }

  func key(_ model: Int, _ id: Int) -> Key {
    Key(model: model, version: inputs[model]?.version ?? 0, id: id)
  }

  func choice(_ now: TimeInterval, standingOnly: Bool = false) -> Plan {
    var plan = Plan(spare: ceiling)
    let standing = Set(entries.compactMap { key, entry -> Key? in
      if case .standing = entry.state { return key }
      return nil
    })
    // Reserve the index response too. An oversized index leaves this scan at level 0.
    for i in inputs.indices where !standingOnly && inputs[i] != nil && indexes[i] == nil {
      let index = key(i, -1), length = lengths[i] ?? BlockPack.first
      let failure = failures[file(index)]
      guard length <= plan.spare, failure?.count != 3, failures[file(key(i, 0))]?.count != 3 else { continue }
      plan.want.append(index)
      if (failure?.retry ?? 0) <= now { plan.spare -= length }
    }
    let room = plan.spare
    var models = [BlockChoice.Model](), slots = [Int]()
    for i in inputs.indices {
      guard let input = inputs[i], let blocks = indexes[i], let root = blocks.first else { continue }
      let loaded: @Sendable (Int) -> Bool = {
        standing.contains(Key(model: i, version: input.version, id: $0))
      }
      if standingOnly && !loaded(root.id) { continue }
      let cost: @Sendable (Block) -> Double = {
        if loaded($0.id) { return Double($0.residentBytes) }
        return standingOnly ? .infinity : Double($0.readBytes)
      }
      let bytes = Int(cost(root))
      guard bytes <= plan.spare else { continue }
      plan.spare -= bytes
      slots.append(i)
      models.append(.init(blocks: blocks, view: input.view, cost: cost, loaded: loaded))
    }
    let made = BlockChoice.choose(models, room: Double(room), target: target)
    for pick in made.want {
      let model = models[pick.model]
      if pick.id != 0 { plan.spare -= Int(model.cost(model.blocks[pick.id])) }
      plan.want.append(key(slots[pick.model], pick.id))
    }
    plan.draw = made.draw.map { key(slots[$0.model], $0.id) }
    return plan
  }

  // A spare can only help if its root still fits and no ancestor has given up refining.
  private func reusable(_ item: Key, want: Set<Key>) -> Bool {
    let root = Key(model: item.model, version: item.version, id: 0)
    guard want.contains(root), let blocks = indexes[item.model] else { return false }
    var parent = blocks[item.id].parent
    while parent >= 0 {
      if blocks[parent].children.isEmpty { return false }
      parent = blocks[parent].parent
    }
    return true
  }

  func reconcile(_ plan: Plan) {
    let want = Set(plan.want)
    let before = reads
    let shared = Set(plan.want.compactMap { key -> UUID? in
      if case .reading(let id) = entries[key]?.state { return id }
      return nil
    })
    var spare = [Key]()
    var excess = -plan.spare
    for (key, entry) in entries {
      if want.contains(key) {
        entries[key]?.used = tick
        continue
      }
      switch entry.state {
      case .reading(let id):
        // The response will still contain these bytes if any neighbour is waiting.
        if !shared.contains(id) { entries[key] = nil }
      case .ready: entries[key] = nil
      case .preparing: entries[key]?.state = .dropping
      case .standing:
        if reusable(key, want: want) {
          excess += entry.bytes
          spare.append(key)
        } else { entries[key]?.state = .dropping }
      case .dropping: break
      }
    }
    // A warning can leave less room than the nodes still owned by the scene.
    // Shed pending work in reverse priority before asking it to evict standing nodes.
    var over = bytes - ceiling
    for key in plan.want.reversed() {
      if over <= 0 { break }
      guard let entry = entries[key] else { continue }
      switch entry.state {
      case .reading(let id):
        for (part, other) in entries {
          guard case .reading(let job) = other.state, job == id else { continue }
          entries[part] = nil
          over -= other.bytes
        }
      case .ready:
        entries[key] = nil
        over -= entry.bytes
      case .preparing: entries[key]?.state = .dropping
      case .standing, .dropping: break
      }
    }
    for id in before.subtracting(reads) { tasks[id]?.cancel() }

    guard excess > 0 else { return }
    spare.sort { a, b in
      let x = entries[a]?.used ?? 0, y = entries[b]?.used ?? 0
      if x != y { return x < y }
      return a.id == b.id ? a.model < b.model : a.id > b.id
    }
    var kept = Set(spare)
    while excess > 0, let i = spare.firstIndex(where: { item in
      let children = indexes[item.model]?[item.id].children ?? []
      return !children.contains { kept.contains(key(item.model, $0)) }
    }) {
      let old = spare.remove(at: i)
      kept.remove(old)
      excess -= entries[old]?.bytes ?? 0
      entries[old]?.state = .dropping
    }
  }

  func schedule(_ plan: Plan, now: TimeInterval) {
    var deadline = rest > now ? rest : TimeInterval.infinity
    var free = (rest > now ? 1 : 4) - reads.count
    var room = ceiling - bytes
    func due(_ key: Key) -> Bool {
      entries[key] == nil && !purging.contains(file(key)) && (failures[file(key)]?.retry ?? 0) <= now
    }
    for item in plan.want where entries[item] == nil {
      if let retry = failures[file(item)]?.retry, retry > now { deadline = min(deadline, retry) }
      guard !opening, free > 0, due(item) else { continue }
      if item.id < 0 {
        let length = lengths[item.model] ?? BlockPack.first
        guard length <= room else { continue }
        start(item, blocks: [], length: length)
        room -= length
      } else {
        guard let blocks = indexes[item.model] else { continue }
        let block = blocks[item.id]
        let siblings = block.parent < 0 ? [block.id] : blocks[block.parent].children
        var group = [Block]()
        for id in siblings {
          let next = blocks[id]
          let adjacent = group.last.map { $0.start + $0.length == next.start } ?? true
          if !due(key(item.model, id)) || !adjacent {
            if group.contains(where: { $0.id == item.id }) { break }
            group.removeAll()
          }
          if due(key(item.model, id)) { group.append(next) }
        }
        let more = group.reduce(0) { $0 + $1.readBytes }
        guard more <= room else { continue }
        start(item, blocks: group, length: more)
        room -= more
      }
      free -= 1
    }
    timer(deadline)
  }
}
