"""Explicitly staged counterfactual. None of these sources ships in an app."""
import math
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent


def change(path, token, replacement):
    src = path.read_text()
    if src.count(token) != 1:
        raise ValueError(f"Expected exactly one {token} in {path}")
    path.write_text(src.replace(token, replacement))


def limits(folder):
    # Round the enclosing prism out once, before any owner trial.
    result = {}
    for site in ["homes","factory","ranch"]:
        side = top = 0
        for p in folder.glob(f"{site}-*/sweeps.txt"):
            ticks = (p.parent/"ticks.jsonl").open()
            import json
            with ticks:
                x,y,z = json.loads(next(ticks))["truth"]
            for line in p.read_text().splitlines():
                r = list(map(float,line.split()))
                if r[13] != 1.32:
                    continue
                side=max(side,abs(r[1]-x)+r[10],abs(r[3]-z)+r[12])
                top=max(top,r[2]-y+r[11]+r[13])
        if not side:
            raise ValueError(f"No sweep requested for {site}")
        result[site]=[math.ceil(side*100)/100,math.ceil(top*100)/100]
    return result


def stage(root):
    # A query can use a confirmation only when the whole sweep is inside.
    # No cell is written free. Support, live obstructions, exclusion, mission,
    # yaw, start proximity, exposure and guard tests remain in force.
    vol = root / "DroneExplore/Volume.swift"
    exp = root / "DroneExplore/Explorer.swift"
    loss = root / "Compare/Loss.swift"
    shutil.copy(HERE/"Hand.swift",root/"Compare/Hand.swift")
    shutil.copy(HERE/"Confirmation.swift",vol.parent)
    change(vol,"  var ground = true","  var confirmation: Confirmation?\n  var ground = true")
    change(vol,"    let lift = onPad && v.y > 0.999999", """    let lift = onPad && v.y > 0.999999
    let certified = lift && confirmation?.encloses(p,p+v*limit,h) == true""")
    change(vol,"for y in bottom...top where !open(Key(x, y, z), lifting: lift) { return d }", """for y in bottom...top {
            let k = Key(x,y,z)
            if open(k,lifting:lift) { continue }
            guard certified, self.within(k.centre.flat), !excluded.contains(k), !lintels.contains(k.column),
              evidence.intact(k.tile) else { return d }
            if y <= Key(Point(0,padHeight+0.04,0)).y {
              guard pad.contains(k.column), !padObstacle.contains(k.column) else { return d }
            } else if state(k) != .unknown { return d }
          }""")
    change(vol,"    let proof = CellProof(view,", """    if spin {
      for key in blocked { volume.mark(key, solid:true) }
      return
    }
    let proof = CellProof(view,""")
    # The copied extension is visible only in Compare's disposable build.
    with exp.open("a") as f:
        f.write("""
extension DroneExplorer {
  public func simulatedConsent(side:Double,top:Double) {
    if let p = survey?.volume.launch {
      survey?.volume.confirmation = Confirmation(pad:p,side:side,top:top)
    }
  }
}
""")
    token = "    try explorer.begin(scan: scan, space: site.world.space, profile: drone.profile, resume: nil)"
    change(loss,token,token+r'''
    let env = ProcessInfo.processInfo.environment
    if env["TEST_CONFIRMED"] == "yes", let info = env["TEST_SIZES"]?.data(using:.utf8) {
      let sizes = try JSONDecoder().decode([String:[Double]].self,from:info)
      let name = site.world.home == 8 ? "factory" : site.world.home == 9 ? "ranch" : "homes"
      guard let s = sizes[name] else { throw DroneFailure.unsupported }
      let photos = env["SORTIE_PHONE_SCAN"] == "pictures"
      let objects = Pass.objections(Pass.images(site),pad:scan.launch.position,side:s[0],top:s[1],pictures:photos)
      FileHandle.standardError.write(Data(("objections " + String(objects.count) + "\n").utf8))
      if objects.isEmpty { explorer.simulatedConsent(side:s[0],top:s[1]) }
    }''')
