from pathlib import Path
import sys
p=Path(sys.argv[1]);s=p.read_text()
assert 'var audited' not in s
s=s.replace('  var evidence = Tiles()', '''  var hintsOnFree = [(Int,Key)]()
  var legacy = false
  var confirmed = Set<Key>()
  var audited = Set<Key>()
  var suppliers = [Key: Set<Int>]()
  var evidence = Tiles()''').replace('    evidence.vote(key, solid: solid)','    audited.insert(key)\n    evidence.vote(key, solid: solid)').replace('            free.insert(key)','            if !spin { volume.suppliers[key,default:[]].insert(y*w+x) }\n            free.insert(key)')
s=s.replace('            blocked.insert(k)', '            volume.confirmed.insert(k)\n            blocked.insert(k)')
assert 'volume.suppliers[key' in s and 'volume.confirmed.insert(k)' in s
s=s.replace('        if let first = possible[k]', '        if volume.state(k) == .free { volume.hintsOnFree.append((i,k)) }\n        if let first = possible[k]')
s=s.replace('    let radius = spin ?', '    let legacy = volume.legacy\n    let radius = spin ?').replace('      if !spin && view.possibleObstacles == nil', '      if legacy || (!spin && view.possibleObstacles == nil)')
p.write_text(s)
