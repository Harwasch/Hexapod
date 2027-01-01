import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSimulated
@testable import DroneSupport

@Test func confirmationIsLimited() {
  let side = 0.85, rise = 1.32
  let p = P(0,0.032,0), h = P(0.6,0.45,0.6)
  let end = p+P(0,rise,0)
  let claim = Confirmation(pad:p,side:side,top:1.9)
  #expect(claim.encloses(p,end,h))
  #expect(!claim.encloses(p,end+P(0,0.01,0),h))
  #expect(!claim.encloses(p,end,h+P(0,0.2,0)))
  #expect(!claim.encloses(p,end,h+P(1,0,1)))
  #expect(!claim.encloses(p,end+P(0.26,0,0),h))
}

@Test func passCells() throws {
  guard let root = ProcessInfo.processInfo.environment["PHONE_HAND"] else { return }
  for name in ["homes","factory","ranch"] {
    for seed in 1...(name=="homes" ? 8 : 18) {
      let site = try Site(name,seed:UInt64(seed))
      let w = site.world
      let p = w.launch.position
      let column = try Column(root,name,w)
      let air = Set(column.air(p))
      var guaranteed = Set<Key>(), touched = Set<Key>()
      var worst = 0.0
      for i in 0...1500 {
        let time = Double(i)/100
        let hand = Pass.pose(p,time)
        let reported = Pass.report(w,time)
        let error = Pass.error(time)
        worst = max(worst,error)
        #expect(SpinRegistration.length(reported.position-hand.position) <= error)
        for (pose,erosion) in [(reported,error),(hand,0.0)] {
          let half = Pass.half - erosion
          let lo = Key(pose.position-half), hi = Key(pose.position+half)
          guard lo.x<=hi.x,lo.y<=hi.y,lo.z<=hi.z else { continue }
          for x in lo.x...hi.x { for y in lo.y...hi.y { for z in lo.z...hi.z {
            let k = Key(x,y,z)
            if air.contains(k) {
              if erosion == 0 { touched.insert(k) } else { guaranteed.insert(k) }
            }
          }}}
        }
      }
      #expect(guaranteed.isSubset(of:touched))
      print("hand",name,seed,air.count,touched.count,guaranteed.count,worst)
      let lines = air.subtracting(guaranteed).sorted().map { "\($0.x) \($0.y) \($0.z)" }
      try lines.joined(separator:"\n").write(toFile:root+"/\(name)-\(seed)/untouched.txt",atomically:true,encoding:.utf8)
    }
  }
}
