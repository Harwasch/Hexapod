import DroneKit
import Foundation
import Testing
@testable import DroneSimulated

private let reviewColumn = LaunchColumn(pad:[0,0.032,0],halfWidth:0.81,top:2.04,rise:1.32)!

private func context() -> LaunchReviewContext {
  LaunchReviewContext(aircraft:UUID(),phone:UUID(),mission:UUID(),start:UUID(),
    tracking:UUID(),column:reviewColumn)
}

// Isolate the handoff from the availability of real image evidence.
private func reviewed(_ c: LaunchReviewContext, missing: Bool = false) -> LaunchInspection {
  let s = LaunchInspection(c)
  for i in 0...30 {
    let f = Double(i)/30
    s.observe(time:0.1*Double(i),phone:[0,0.18+min(1,f*2)*0.9,max(0,2*f-1)*1.1],error:0.01,
      sharpAndLit:true,objection:false) { point in
        !missing || point.x < 0
      }
  }
  return s
}

@Test func staleOrIncompleteReviewsNeverEnableConfirmation() {
  let c = context()
  #expect(reviewed(c,missing:true).confirm(c,at:3.1) == nil)
  #expect(reviewed(c).confirm(c,at:6.1) == nil)
  for reason in LaunchInvalidation.allCases {
    let s = reviewed(c)
    s.invalidate(reason)
    #expect(s.confirm(c,at:3.1) == nil)
  }
  let s = reviewed(c)
  s.observe(time:3.1,phone:[0,1,1],error:0.01,sharpAndLit:true,objection:true){ _ in true }
  #expect(s.confirm(c,at:3.2) == nil)
}

@Test func oneClimbOneAircraftOnePhone() throws {
  let c = context()
  let s = reviewed(c)
  let receipt = try #require(s.confirm(c,at:3.1))
  #expect(s.confirm(c,at:3.1) == nil)
  let gate = SimulatedReviewGate(c)
  var other = c
  other.phone = UUID()
  #expect(!gate.take(receipt,current:other,at:3.2))
  #expect(gate.take(receipt,current:c,at:3.2))
  #expect(!gate.take(receipt,current:c,at:3.2))
  #expect(!SimulatedReviewGate(c).take(receipt,current:c,at:3.2))
  let second = try #require(reviewed(other).confirm(other,at:3.1))
  #expect(!gate.take(second,current:other,at:3.2))
  let p = c.column.pad, h = ReviewPoint(0.7,0.6,0.7), end = p+ReviewPoint(0,1.32,0)
  #expect(gate.includes(c,p,end,h,at:3.3))
  #expect(!gate.includes(c,p,end + ReviewPoint(0,0.01,0),h,at:3.3))
  #expect(!gate.includes(c,p,end + ReviewPoint(0.01,0,0),h,at:3.3))
  #expect(!gate.includes(c,p,end,h+0.15,at:3.3))
  #expect(!gate.includes(c,end,p,h,at:3.3))
  gate.end()
  #expect(!gate.includes(c,p,end,h,at:3.4))
  #expect(!gate.take(receipt,current:c,at:3.4))
}

@Test func changedOrExpiredAfterPress() throws {
  let c = context()
  for i in 0...7 {
    let s = reviewed(c)
    let receipt = try #require(s.confirm(c,at:3.1))
    var changed = c
    switch i {
    case 0: changed.start = UUID()
    case 1: changed.mission = UUID()
    case 2: changed.tracking = UUID()
    case 3: changed.phone = UUID()
    case 4: changed.aircraft = UUID()
    case 5: changed.column = LaunchColumn(pad:[0.1,0.032,0],halfWidth:0.81,top:2.04,rise:1.32)!
    case 6: s.invalidate(.person)
    default: break
    }
    #expect(!SimulatedReviewGate(c).take(receipt,current:changed,at:i == 7 ? 6.2 : 3.2))
  }
}

@Test func inspectionMovement() throws {
  let world = SimulatedWorld(home:1,seed:901)
  for h in [0.4,0.70,0.81,0.91] {
    for style in ReviewPath.Style.allCases where h == 0.81 || style == .standard || style == .short || style == .child {
      var c = context()
      let top = h == 0.4 ? 1.70 : h+1.23
      c.column = LaunchColumn(pad:world.launch.position,halfWidth:h,top:top,rise:1.32)!
      let path = ReviewPath(style:style,half:h,top:top)
      for photos in [false,true] {
        let trial = SimulatedInspection.run(world,c,path:path,pictures:photos)
        let count = trial.review.points.count
        print("motion",style.rawValue,h,photos,path.duration,count,trial.body.count,
          trial.geometry.union(trial.body).count,trial.witnessed.count,trial.review.missing.count,
          trial.usable,trial.count,trial.worst,trial.alarm,trial.terminal)
        #expect(trial.body.isDisjoint(with:trial.witnessed))
        #expect(count == trial.body.count+trial.witnessed.count+trial.review.missing.count)
        if [.half,.away,.beside,.hurry,.dark].contains(style) {
          #expect(trial.review.confirm(c,at:path.duration) == nil)
        }
      }
    }
  }
}

@Test func launchReviewScreen() {
  let c = context()
  let unfinished = reviewed(c,missing:true)
  #expect(unfinished.state(at:3.1).line == nil)
  #expect(!unfinished.missing.isEmpty)
  let full = reviewed(c)
  #expect(full.state(at:3.1).line == "Air above clear?")
  #expect(full.confirm(c,at:3.1) != nil)
  #expect(full.state(at:3.2).line == "Confirmed")
  full.invalidate(.objection)
  #expect(full.state(at:3.3).line == "Clear this and repeat")
}

// Compare camera sampling only. Object detectors always get the same 5 Hz.
// Do not re-fit or select any threshold on the held-out object fixtures.
@Test func denserInspection() {
  let w = SimulatedWorld(home:1,seed:901)
  for h in [0.4,0.70,0.81,0.91] {
    for style in [ReviewPath.Style.standard,.short,.child] {
      var c = context()
      let top = h == 0.4 ? 1.70 : h+1.23
      c.column = LaunchColumn(pad:w.launch.position,halfWidth:h,top:top,rise:1.32)!
      let path = ReviewPath(style:style,half:h,top:top)
      for pictures in [true,false] {
        let run = SimulatedInspection.run(w,c,path:path,pictures:pictures,samples:3)
        let holes = run.review.missing
        print("densePass",style.rawValue,h,pictures,run.body.count,run.witnessed.count,
          holes.count,run.usable,run.count,run.alarm,run.terminal)
        if !holes.isEmpty { #expect(run.terminal != .confirm) }
      }
    }
  }
}
