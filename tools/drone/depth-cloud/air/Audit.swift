import DroneKit
import DroneSimulated
import Foundation
import Testing
@testable import DroneExplore

private let env = ProcessInfo.processInfo.environment
private struct Sample {
  var metres=[Float](repeating:0,count:2304)
  var hints=[Float](repeating:0,count:2304)
  var relative: Double
}
private func replay(_ file:String) throws -> [Double:Sample] {
  var records=[Double:Sample]()
  for line in try String(contentsOfFile:file,encoding:.utf8).split(separator:"\n") {
    let a=line.split(separator:" ")
    let t=Double(a[1])!
    if a[0]=="F" {
      if records[t]==nil { records[t]=Sample(relative:Double(a[2])!) }
    } else if a[0]=="M" { records[t]!.hints[Int(a[2])!]=Float(a[3])! }
    else if a[0]=="Z" { records[t]!.metres[Int(a[2])!]=Float(a[3])! }
  }
  return records
}
private struct Score {
  let boxes:[SimBox]
  let body = SimulatedWorld.profile.halfExtents
  var radius:Double { hypot(body.x,body.z) }
  var cache=[Key:[(Int,Int)]]()
  var open=Set<Key>(), touch=Set<Key>()
  var text=""
  mutating func links(_ k:Key)->[(Int,Int)]{
    if let a=cache[k] {return a}
    var a=[(Int,Int)]()
    let p=k.centre
    for (i,b) in boxes.enumerated() {
      let d=b.distance(from:p)
      if d>radius+0.14 {continue}
      var f=0
      if d<1e-9 {f+=1}
      if b.distance(from:p,halfExtents:Point(repeating:0.08-1e-9))==0 {f+=2}
      if d<=radius {f+=4}
      if b.distance(from:p,halfExtents:body)==0 {f+=8}
      if b.distance(from:p,halfExtents:Point(repeating:0.08))<=radius {f+=16}
      if f>0 {a.append((i,f))}
    }
    cache[k]=a
    return a
  }
  mutating func count(_ v: inout Volume, _ n:Int) {
    for (j,k) in v.hintsOnFree {
      let real = links(k).contains { $0.1 & 2 != 0 }
      text+="H \(n) \(j) \(real ? 1 : 0)\n"
    }
    v.hintsOnFree.removeAll(keepingCapacity:true)
    for k in v.confirmed {
      let real = links(k).contains { $0.1 & 2 != 0 }
      text+="C \(n) \(k.x) \(k.y) \(k.z) \(real ? 1 : 0) \(open.contains(k) ? 1 : 0)\n"
    }
    v.confirmed.removeAll(keepingCapacity:true)
    for k in v.audited {
      let state=v.state(k) == .free
      if state==open.contains(k) {continue}
      let l=links(k)
      if state {open.insert(k)} else {open.remove(k)}
      for (i,f) in l {
        if f & 8 != 0 {
          if state {touch.insert(k)} else {touch.remove(k)}
        }
        let sites=state && f & 2 != 0 ? (v.suppliers[k] ?? []).sorted().map{String($0)}.joined(separator:",") : ""
        text+="V \(n) \(k.x) \(k.y) \(k.z) \(i) \(f) \(state ? 1 : 0) \(sites)\n"
      }
    }
    let h=Point(radius,body.y,radius)+0.08
    var tiny=0,full=0
    for k in touch {
      if v.freeTravel(from:k.centre,along:[0,1,0],halfExtents:body,limit:0.001)==0.001 {tiny+=1}
      if v.freeTravel(from:k.centre,along:[0,1,0],halfExtents:h,limit:0.001)==0.001 {full+=1}
    }
    text+="S \(n) \(open.count) \(touch.count) \(tiny) \(full)\n"
    v.audited.removeAll(keepingCapacity:true)
    v.suppliers.removeAll(keepingCapacity:true)
  }
}
@Test func depthAudit() throws {
  for key in env["KEYS"]!.split(separator:" ") {
    let id=Int(key)!
    let path=env["B"]!+"/baseline/home-\(id)/"
    let frames=try String(contentsOfFile:path+"worker.log",encoding:.utf8).split(separator:"\n").filter{$0.hasPrefix("depth ")}.map{try JSONDecoder().decode(DepthRecord.self,from:Data($0.dropFirst(6).utf8)).view}
    var w=SimulatedWorld(home:1,seed:UInt64(id))
    w.walls = .own
    let truth=try JSONDecoder().decode([[Point]].self,from:Data(contentsOf:URL(fileURLWithPath:path+"boxes.json")))
    precondition(w.boxes.map{[$0.low,$0.high]}==truth)
    for legacy in [true,false] {
    let tags=env["TAGS"]!.split(separator:" ").filter { ($0=="control" || $0=="final") == legacy }
    if tags.isEmpty {continue}
    var s=Survey(volume:Volume(space:w.space,launch:w.launch.position))
    s.volume.legacy=legacy
    let scan=w.spinScan(rgb:false,extended:true)
    for f in scan.keyframes {s.observe(f.depth,spin:true)}
    for i in 0...5 {
      let p=w.launch.position+Point(0.008,1.205-0.24*Double(i),0.008)
      s.observe(w.phoneDepth(camera:SimulatedWorld.pose(at:p,yaw:0),time:Double(scan.keyframes.count+i)*0.5),spin:true)
    }
    try s.volume.mesh(scan)
    print("lift",id,legacy,s.volume.freeTravel(from:w.launch.position,along:[0,1,0],halfExtents:Point(0.32,0.18,0.32),limit:1.2))
    s.volume.ground=false
    var initScore=Score(boxes:w.boxes)
    initScore.count(&s.volume,-1)
    for tag in tags {
      var survey=s, score=initScore
      let records=try replay(path+tag+".txt")
      for (n,frame) in frames.enumerated() {
        let r=records[frame.time]!
        if tag=="control" {precondition(frame.metres==r.metres && frame.relativeError==r.relative)}
        if r.relative>0 {
          var f=frame
          if tag != "control" && tag != "final" { f.possibleObstacles=r.hints }
          f.metres=r.metres
          f.relativeError=r.relative
          survey.observe(f)
        }
        score.count(&survey.volume,n)
      }
      try score.text.write(toFile:env["A"]!+"/\(tag)-\(id).events",atomically:true,encoding:.utf8)
    }
    }
    print("mapped",id,frames.count)
  }
}
