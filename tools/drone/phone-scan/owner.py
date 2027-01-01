"""Explicitly staged counterfactual. None of these sources ships in an app."""
import json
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


def requests(folder):
    """Plan against one observed sweep per seed. A larger live sweep cannot use it."""
    result = {}
    for p in folder.glob("*-*/sweeps.txt"):
        rows = [list(map(float,line.split())) for line in p.read_text().splitlines()]
        rows = [r for r in rows if len(r) == 14 and r[13] == 1.32]
        if not rows:
            continue
        with (p.parent/"ticks.jsonl").open() as ticks:
            x,y,z = json.loads(next(ticks))["truth"]
        boxes = []
        for r in rows:
            side = max(abs(r[1]-x)+r[10],abs(r[3]-z)+r[12])
            top = r[2]-y+r[11]+r[13]
            boxes.append([math.ceil(100*side)/100, math.ceil(100*top)/100])
        result[p.parent.name] = min(boxes)
    return result


def stage(root):
    # A query can use a confirmation only when the whole sweep is inside.
    # No cell is written free. Support, live obstructions, exclusion, mission,
    # yaw, start proximity, exposure and guard tests remain in force.
    vol = root / "DroneExplore/Volume.swift"
    exp = root / "DroneExplore/Explorer.swift"
    loss = root / "Compare/Loss.swift"
    for name in ["InspectionAlarm","ReviewPath","SimulatedReviewGate"]:
        shutil.copy(HERE/(name+".swift"),root/"Compare")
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
    # Only the isolated input to the launch decision sees the column.
    # Never install it on the explorer or the map used on following ticks.
    with exp.open("a") as f:
        f.write("""
extension DroneExplorer {
  public func simulatedConsent(_ original: any FreeSpace, for c: LaunchColumn) -> any FreeSpace {
    guard var snapshot = original as? Volume, snapshot.launch == c.pad else { return original }
    snapshot.confirmation = Confirmation(pad:c.pad,side:c.halfWidth,top:c.top)
    return snapshot
  }
}
""")
    token = "  private var guardCore: FlightGuardCore"
    change(loss,token,token+"""
  private var reviewAnswer: LaunchResponse?
  private var reviewGate: SimulatedReviewGate?
""")
    token = "    try explorer.begin(scan: scan, space: site.world.space, profile: drone.profile, resume: nil)"
    change(loss,token,token+r'''
    let env = ProcessInfo.processInfo.environment
    if env["TEST_CONFIRMED"] == "yes", let info = env["TEST_SIZES"]?.data(using:.utf8) {
      let sizes = try JSONDecoder().decode([String:[Double]].self,from:info)
      let name = site.world.home == 8 ? "factory" : site.world.home == 9 ? "ranch" : "homes"
      if let s = sizes[name + "-" + String(site.world.seed)],
        let col = LaunchColumn(pad:scan.launch.position,halfWidth:s[0],top:s[1],rise:1.32) {
        let photos = env["SORTIE_PHONE_SCAN"] == "pictures"
        let ctx = LaunchReviewContext(aircraft:UUID(),phone:UUID(),mission:UUID(),start:UUID(),
          tracking:UUID(),column:col)
        let path = ReviewPath(half:s[0],top:s[1])
        let pass = SimulatedInspection.run(site.world,ctx,path:path,pictures:photos,start:-path.duration,
          samples:env["TEST_REVIEW_HZ"] == "15" ? 3 : 1)
        reviewGate = SimulatedReviewGate(ctx)
        reviewAnswer = pass.review.confirm(ctx,at:0)
        let row = "inspection \(s) \(pass.terminal) \(pass.alarm) \(pass.body.count) \(pass.witnessed.count) \(pass.review.missing.count) \(pass.usable) \(pass.count)\n"
        FileHandle.standardError.write(Data(row.utf8))
      } else { FileHandle.standardError.write(Data("inspection unavailable\n".utf8)) }
    }''')
    change(loss, """    let map = order.space ?? explorer.freeSpace()
    let command: FlightGuardCore.OperatorCommand =
      launch == nil && i >= 20 && latest.usableLock ? .takeOff : .none""",
           """    var map = order.space ?? explorer.freeSpace()
    var command: FlightGuardCore.OperatorCommand = .none
    if launch == nil, i >= 20, latest.usableLock, let answer = reviewAnswer,
       let gate = reviewGate, gate.take(answer,current:answer.context,at:state.now) {
      map = explorer.simulatedConsent(map,for:answer.context.column)
      command = .takeOff
      gate.end()
    }""")
