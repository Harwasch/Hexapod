from pathlib import Path
import sys
root=Path(sys.argv[1])
p=root/'DroneKit/Sources/DroneKit/Seams.swift'
s=p.read_text()
assert 'possibleObstacles' not in s
p.write_text(s.replace('  public var clearRanges: ClearRanges?', '''  public var clearRanges: ClearRanges?
  /// Optional stereo grid of unconfirmed obstacles, in optical-axis metres.
  /// Zero means absent. These sites supply no distance or clear evidence.
  public var possibleObstacles: [Float]?'''))
p=root/'DroneExplore/Sources/DroneExplore/Volume.swift'
s=p.read_text()
s=s.replace('  var sightings:', '  private(set) var possible = [Key: Point]()\n  var sightings:')
s=s.replace('  /// Integrate one vote',Path(__file__).with_name('clip').read_text()+'  /// Integrate one vote')
s=s.replace('      view.camera.sane,','      view.possibleObstacles == nil || view.possibleObstacles?.count == w * h,\n      view.camera.sane,')
s=s.replace('    if volume.atlas != nil {','''    let dx = view.camera.rotate(.init(1, 0, 0))
    let dy = view.camera.rotate(.init(0, -1, 0))
    let axis = view.camera.rotate(.init(0, 0, -1))
    var blocked = Set<Key>()
    // Collect every suspect endpoint before casting any rays. Re-observing
    // the same voxel requires the same displacement as independent clear ranges.
    if !spin, let hints = view.possibleObstacles {
      for i in hints.indices where hints[i] > 0 && hints[i] <= 2.5 {
        let u = ((Double(i % w) + 0.5) / Double(w) - lens.cx) / lens.fx
        let v = ((Double(i / w) + 0.5) / Double(h) - lens.cy) / lens.fy
        let k = Key(p + (axis + dx * u + dy * v) * Double(hints[i]))
        if let first = possible[k] {
          if (p - first).length >= 0.18 {
            blocked.insert(k)
            volume.atlas?.obstruct(k.centre)
          }
        } else {
          possible[k] = p
        }
      }
    }
    if volume.atlas != nil {''')
s=s.replace('''    let dx = view.camera.rotate(.init(1, 0, 0))
    let dy = view.camera.rotate(.init(0, -1, 0))
    let axis = view.camera.rotate(.init(0, 0, -1))
    var free = Set<Key>()
    var blocked = Set<Key>()''','''    var free = Set<Key>()''')
s=s.replace('            var r = 0.0\n            while r + Key.size < far {','''            let clear = unobstructed(p, direction / length, far)
            var r = 0.0
            while r + Key.size < clear {''')
s=s.replace('''        while s < edge {
          free.insert(Key(p + unit * s))''','''        let clear = unobstructed(p, unit, edge)
        while s < clear {
          let key = Key(p + unit * s)
          // A stereo ray grazing a corner can pass beside a thin leg.
          // Require it to pass through the voxel's inscribed sphere.
          let offset = key.centre - p
          let along = (unit * offset).sum()
          if view.possibleObstacles == nil
            || (along >= 0 && along < clear && (offset - unit * along).length < Key.size / 2)
          {
            free.insert(key)
          }''')
s=s.replace('    for key in blocked { volume.mark(key, solid: true) }','''    for key in blocked {
      possible.removeValue(forKey: key)
      volume.mark(key, solid: true)
    }''')
assert s.count('var blocked = Set<Key>')==1
assert s.count('let clear = unobstructed')==2
p.write_text(s)
