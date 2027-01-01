import DroneKit
import Foundation

extension Volume {
  mutating func exclude(_ mark: ScanExclusion) throws {
    guard mark.low.sane, mark.high.sane, (mark.high - mark.low).min() >= 0 else {
      throw DroneFailure.refused("Invalid exclusion")
    }
    if exclusions.contains(mark) { return }
    let a = Key(mark.low)
    let b = Key(mark.high)
    let count = Int64(b.x - a.x + 1) * Int64(b.y - a.y + 1) * Int64(b.z - a.z + 1)
    guard count <= 500_000, Int64(excluded.count) + count <= 1_000_000, exclusions.count < 4096
    else {
      throw DroneFailure.refused("Exclusion budget")
    }
    exclusions.insert(mark)
    for x in a.x...b.x {
      for z in a.z...b.z {
        for y in a.y...b.y {
          let k = Key(x, y, z)
          excluded.insert(k)
          padObstacle.insert(k.column)
        }
      }
    }
    atlas?.exclude(mark)
  }

  mutating func warn(_ d: DepthView) {
    guard !d.warnings.isEmpty else { return }
    guard d.camera.sane, d.warnings.count <= 49152 else {
      invalidPoles = true
      return
    }
    for ray in d.warnings {
      guard ray.sane else {
        invalidPoles = true
        return
      }
      let p = d.camera.position + d.camera.rotate(ray)
      guard p.sane else {
        invalidPoles = true
        return
      }
      // Warnings can only remove permission. Keep an unregistered view
      // from advertising any free coverage in the first place.
      let key = Key(p)
      excluded.insert(key)
      if p.y <= padHeight + Key.size + 0.04 { padObstacle.insert(key.column) }
      atlas?.obstruct(p)
    }
  }
}

extension SurveyGrid {
  mutating func exclude(_ mark: ScanExclusion) {
    let a = max(0, Self.bin(mark.low.y - base))
    let b = min(levels - 1, Self.bin(mark.high.y - base))
    guard a <= b else { return }
    let mask = (UInt64.max << a) & (UInt64.max >> (63 - b))
    for x in Self.bin(mark.low.x)...Self.bin(mark.high.x) {
      for z in Self.bin(mark.low.z)...Self.bin(mark.high.z) {
        columns[Self.id(x, z), default: Column()].blocked |= mask
      }
    }
  }
}
