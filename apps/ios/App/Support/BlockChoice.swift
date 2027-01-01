import Foundation

/// The web viewer's choose.ts. Both viewers answer to the same camera paths.
struct BlockChoice: Sendable {
  struct View: Decodable, Equatable, Sendable {
    let eye: SIMD3<Double>
    let planes: [SIMD4<Double>]
    let pixels: Double

    func distance(_ box: Block.Box) -> Double {
      let dx = max(box.low.x - eye.x, 0, eye.x - box.high.x)
      let dy = max(box.low.y - eye.y, 0, eye.y - box.high.y)
      let dz = max(box.low.z - eye.z, 0, eye.z - box.high.z)
      return hypot(hypot(dx, dy), dz)
    }

    func inSight(_ box: Block.Box) -> Bool {
      planes.allSatisfy { p in
        let x = p.x * (p.x > 0 ? box.high.x : box.low.x)
        let y = p.y * (p.y > 0 ? box.high.y : box.low.y)
        let z = p.z * (p.z > 0 ? box.high.z : box.low.z)
        return x + y + z + p.w >= 0
      }
    }

    func onScreen(_ block: Block) -> Double {
      let size = block.error * pixels / max(0.3, distance(block.box))
      return inSight(block.box) ? size : size * 0.2
    }
  }

  struct Model: Sendable {
    let blocks: [Block]
    let view: View
    let cost: @Sendable (Block) -> Double
    let loaded: @Sendable (Int) -> Bool

    func size(_ block: Block) -> Double {
      let shown = view.onScreen(block)
      return !block.children.isEmpty && block.children.allSatisfy(loaded) ? shown * 1.25 : shown
    }
  }

  struct Pick: Decodable, Hashable, Sendable {
    let model, id: Int
  }

  let want, draw: [Pick]
  let held, worst: Double

  static func choose(_ models: [Model], room: Double, target: Double) -> Self {
    var want = [Pick](), open = Heap()
    var refined = models.map { _ in Set<Int>() }
    var used = 0.0, held = 0.0
    for (i, model) in models.enumerated() {
      guard let root = model.blocks.first else { continue }
      // Each coarse whole stands even when there is no room for detail.
      used += model.cost(root)
      let pick = Pick(model: i, id: 0)
      want.append(pick)
      open.push(Item(pick: pick, size: model.size(root)))
    }
    while let item = open.pop(), item.size > target {
      let pick = item.pick, model = models[pick.model]
      let children = model.blocks[pick.id].children.map { model.blocks[$0] }
      if children.isEmpty { continue }
      let more = children.reduce(0.0) { $0 + model.cost($1) }
      if used + more > room {
        held = max(held, item.size)
        continue
      }
      used += more
      refined[pick.model].insert(pick.id)
      let parts = children.map { Item(pick: Pick(model: pick.model, id: $0.id), size: model.size($0)) }
      for child in parts.enumerated().sorted(by: { a, b in
        a.element.size == b.element.size ? a.offset < b.offset : a.element.size > b.element.size
      }) {
        want.append(child.element.pick)
        open.push(child.element)
      }
    }

    // Siblings come together. Their parent's visibility decides when to read them.
    var first = [Pick](), later = [Pick]()
    for pick in want {
      let model = models[pick.model], parent = model.blocks[pick.id].parent
      if pick.id == 0 || model.view.inSight(model.blocks[parent].box) { first.append(pick) }
      else { later.append(pick) }
    }

    var worst = 0.0, draw = [Pick]()
    for (i, model) in models.enumerated() {
      guard !model.blocks.isEmpty, model.loaded(0) else { continue }
      var stack = [0]
      while let id = stack.popLast() {
        let block = model.blocks[id]
        if !block.children.isEmpty, refined[i].contains(id), block.children.allSatisfy(model.loaded) {
          stack.append(contentsOf: block.children)
        } else {
          draw.append(Pick(model: i, id: id))
          if !block.children.isEmpty, model.view.inSight(block.box) {
            worst = max(worst, model.view.onScreen(block))
          }
        }
      }
    }
    return Self(want: first + later, draw: draw, held: held, worst: worst)
  }

  private struct Item {
    let pick: Pick
    let size: Double
  }

  private struct Heap {
    var items = [Item]()

    mutating func push(_ item: Item) {
      var i = items.count
      items.append(item)
      while i > 0 {
        let up = (i - 1) / 2
        if items[up].size >= item.size { break }
        items[i] = items[up]
        i = up
      }
      items[i] = item
    }

    mutating func pop() -> Item? {
      let top = items.first
      guard let last = items.popLast(), !items.isEmpty else { return top }
      var i = 0
      while true {
        var next = 2 * i + 1
        if next >= items.count { break }
        if next + 1 < items.count, items[next + 1].size > items[next].size { next += 1 }
        if items[next].size <= last.size { break }
        items[i] = items[next]
        i = next
      }
      items[i] = last
      return top
    }
  }
}
