from pathlib import Path
import sys
p=Path(sys.argv[1])
s=p.read_text()
s=s.replace('    var free = Set<Key>()','''    // A grazing ray can pass beside a leg. Require stereo to cross the
    // inscribed sphere. The denser phone sweep can resolve half that radius.
    let radius = spin ? Key.size / 4 : Key.size / 2
    func crosses(_ key: Key, _ unit: Point, _ limit: Double) -> Bool {
      if !spin && view.possibleObstacles == nil { return true }
      let offset = key.centre - p
      let along = (unit * offset).sum()
      return along >= 0 && along < limit && (offset - unit * along).length < radius
    }
    var free = Set<Key>()''')
s=s.replace('              candidates.insert(Key(p + direction * (r / length)))','''              let key = Key(p + direction * (r / length))
              if crosses(key, direction / length, clear) { candidates.insert(key) }''')
s=s[:s.index('          // A stereo ray')] + '''          if crosses(key, unit, clear) {
''' +s[s.index('            free.insert(key)'):]
p.write_text(s)
