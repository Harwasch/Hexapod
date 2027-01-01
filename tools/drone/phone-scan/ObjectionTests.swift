import DroneKit
import Foundation
import Testing
@testable import DroneSimulated

// Registered before running the new detectors. Old positions are kept for
// comparison. A second, unpublished permutation tests new backgrounds too.
@Test func pictureObjections() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_OBJECTIONS"] == "1" else { return }
  try await withThrowingTaskGroup(of: Void.self) { group in
    for worker in 0..<4 {
      group.addTask {
        for seed in stride(from: 1 + worker, through: 40, by: 4) {
          for kind in ["cord","lamp","edge","door","hand","glass","pole","branch"] {
            try ObjectionTrial.run(kind, seed, held: false)
            try ObjectionTrial.run(kind, seed, held: true)
          }
        }
        for seed in stride(from: 1 + worker, through: 216, by: 4) {
          try ObjectionTrial.run("empty", seed, held: true)
        }
      }
    }
    try await group.waitForAll()
  }
}

@Test func opticalSilenceCannotReportInspection() {
  let camera = SimulatedWorld.pose(at: .zero, yaw: 0)
  for level: UInt8 in [0, 128, 255] {
    let blank = InspectionImage(pose: camera, time: 0,
      luma: Array(repeating: level, count: 256 * 192))
    #expect(!blank.usable)
    #expect(InspectionAlarm.detect([blank,blank,blank], half: 0.8, top: 2).isEmpty)
  }
}

private enum ObjectionTrial {
  static func run(_ kind: String, _ seed: Int, held: Bool) throws {
    let path = ReviewPath()
    let empty = kind == "empty"
    let layout = held ? (seed-1)%3 : 0
    let name = ["homes","factory","ranch"][layout]
    let id = held ? seed + (empty ? 2000 : 1000) : seed
    var w = try Site(layout == 0 ? "home" : name, seed: UInt64(id), layout: id%8).world
    let pad = w.launch.position
    let mask = (seed-1)/3%3
    let gain = held ? [0.5,0.80,1.06][(seed-1)/9%3] : 1.0
    if !held {
      w.boxes = [w.boxes[0],SimBox([-3,2.8,-3],[3,2.9,3],.plaster,0xe9dfce)]
    } else {
      // Empty controls may still have clutter just outside the column.
      var scene = [w.boxes[0]]
      for box in w.boxes.dropFirst() {
        let c = pad + ReviewPoint(0,path.top/2,0)
        if box.distance(from:c,halfExtents:[path.half,path.top/2,path.half]) <= 0 { continue }
        if box.finish == .plaster || box.finish == .stone {
          scene.append(SimBox(box.low,box.high,[.blank,.plaster,.oak][mask],0xe9dfce))
        } else { scene.append(box) }
      }
      w.boxes = scene
    }
    let blank = w
    let x = held ? Double((seed*13+7)%41-20)*0.021 : (Double((17*seed)%40)-19.5)*0.019
    let z = held ? Double((seed*29+3)%41-20)*0.021 : (Double((11*seed+5)%41)-20)*0.019
    let y = 0.38+Double((held ? 31 : 23)*seed%40)*0.026
    var h: ReviewPoint = [0.0175,0.29,0.0175]
    var surface = SimBox.Finish.blank
    var tint = 0xe9dfce
    switch kind {
    case "cord": h = [0.30,0.004,0.004]
    case "lamp": h = [0.12,0.10,0.12]; surface = .light; tint = 0xffeac4
    case "edge": h = [0.30,0.009,0.035]; surface = .oak; tint = 0x8a6937
    case "door": h = [0.21,0.30,0.01]; surface = .plaster
    case "hand": h = [0.045,0.022,0.094]; tint = 0xb77c60
    case "branch": h = [0.25,0.014,0.015]; surface = .oak; tint = 0x8a6937
    case "glass": h = [0.25,0.005,0.17]; surface = .glass; tint = 0x98bbc4
    default: break
    }
    if seed.isMultiple(of:2) { h = [h.z,h.y,h.x] }
    let c = pad + ReviewPoint(x,y,z)
    let b = SimBox(c-h,c+h,surface,tint)
    if !empty { w.boxes.append(b) }
    let invisible = kind == "glass" && seed <= 20
    var frames = [InspectionImage](), depths = [DepthView]()
    var phoneHit = false
    for k in 0...74 {
      let t = Double(k)/5
      let a = path.pose(max(0,t-0.2)).position+pad
      let p = path.pose(t).position+pad
      if !empty && b.intersects(from:a,to:p,halfExtents:.init(repeating:0.085)) {
        phoneHit = true
        break
      }
      let (image,d) = path.image(w,t,gain:gain,transparent:kind == "glass" ? blank : nil,invisible:invisible)
      frames.append(image)
      depths.append(d)
    }
    let cues = InspectionAlarm.detect(frames,half:path.half,top:path.top)
      + InspectionAlarm.depthAlarm(frames,depths,half:path.half,top:path.top)
    var matched = 0, alarm = 0
    for hit in cues {
      let bit = 1 << hit.kind.rawValue
      alarm |= bit
      if empty || invisible { continue }
      let real = path.pose(frames[hit.frame].time)
      let f = InspectionImage(pose:real,time:0,luma:[])
      let start = real.position+pad
      if b.intersects(from:start,to:start+f.ray(hit.pixel%256,hit.pixel/256)*3) {
        matched |= bit
      }
    }
    // Separate, deliberately wrong human answer. No guard action or motor
    // command. Count geometrical contact even when the scan would stop.
    var impact = -1.0, v = 0.0, rise = 0.0
    if !empty {
      for _ in 0...300 {
        let a = pad + ReviewPoint(0,rise,0)
        v += (min(0.6,3*(1.2-rise))-v)*0.01/0.16
        rise += 0.01*v
        if b.intersects(from:a,to:pad+ReviewPoint(0,rise,0),
          halfExtents:SimulatedWorld.profile.halfExtents) {
          impact = rise
          break
        }
        if rise > 1.17 { break }
      }
    }
    print("reviewAlarm",held,kind,seed,name,mask,gain,frames.count,frames.filter(\.usable).count,
      alarm,matched,phoneHit,impact,v,0.08*v*v)
  }
}
