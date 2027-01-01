import Foundation
import DroneKit
@testable import DroneSimulated

// One hand moves laterally and back. +x right, y up. Angles in radians.
// The exercise starts at the placement picture and ends facing up.
struct ReviewPath {
  enum Style: String, CaseIterable { case standard, short, child, tilt, hurry, cut, half, away, dark, beside }
  var style: Style = .standard
  var half = 0.81
  var top = 2.04
  var compressed: Bool { half <= 0.48 && top <= 1.8 }
  var duration: Double { (compressed ? 12.0 : 14.8) * (style == .hurry || style == .half ? 0.5 : 1) }
  func pose(_ t: Double) -> Pose {
    let s = style == .child ? 0.28 : compressed || style == .short ? 0.34 : 0.40
    let h = style == .child ? 0.80 : style == .short ? 0.90 : 1.0
    let path: [[Double]] = [
      [0,0,0.80,0,0,-1.57],[0.6,-0.14,0.64,0,0,-1.42],
      [1.8,-s,0.31,0.13,0.65,-0.1],[3.7,-s,0.36,-0.13,2.61,0.10],
      [5.3,s,0.36,-0.13,3.67,0.10],[6.9,s,0.36,0.13,5.63,0],
      [7.65,s,0.71,0.17,4.54,0.25],[8.5,s,0.90,0.15,5.68,0.40],
      [10.2,s,0.94,-0.15,3.63,0.5],[11.8,-s,0.98,-0.15,2.65,0.55],
      [13.7,-s,0.88,0.15,0.60,0.35],[14.8,0,0.95,0.05,0.1,1.45]]
    let u = min(14.8,t * (style == .half ? 7.4 : 14.8) / duration)
    let i = path.lastIndex { $0[0] < u } ?? 0
    let a = path[i], b = path[i+1]
    func v(_ k: Int) -> Double { a[k] + (b[k]-a[k]) * ((u-a[0])/(b[0]-a[0])) }
    var yaw = v(4)
    if style == .cut { yaw = min(5.0,max(1.3,yaw)) }
    if style == .away { yaw += .pi }
    let p = ReviewPoint(v(1)+(style == .beside ? 1.2 : 0),v(2)*h,v(3))
    return SimulatedWorld.pose(at:p, yaw:yaw, pitch:v(5)+(style == .tilt ? 0.24 : 0))
  }

  func reported(_ w: SimulatedWorld, _ t: Double) -> Pose {
    var q = w.phonePose(pose(t),time:t)
    let start = pose(0)
    q.position -= w.phonePose(start,time:0).position-start.position
    q.position *= w.seed.isMultiple(of: 2) ? 1.02 : 0.98
    return q
  }

  func image(_ w: SimulatedWorld, _ t: Double, gain: Double = 1,
    transparent: SimulatedWorld? = nil, invisible: Bool = false
  ) -> (InspectionImage,DepthView) {
    var camera = pose(t)
    camera.position += w.launch.position
    let render = w.render(camera:camera,lens:InspectionImage.lens,width:256,height:192,time:t,rgb:false)
    var data = render.picture.luma
    var depth = w.depth(camera:camera,lens:InspectionImage.lens,width:96,height:72,time:t)
    var random = w.seed ^ t.bitPattern
    func draw() -> Double {
      random = random &* 6364136223846793005 &+ 1
      return Double(random >> 32)/4294967296
    }
    if let blank = transparent {
      let background = blank.render(camera:camera,lens:InspectionImage.lens,width:256,height:192,time:t,rgb:false)
      let prior = blank.depth(camera:camera,lens:InspectionImage.lens,width:96,height:72,time:t)
      for i in data.indices {
        let base = background.picture.luma[i]
        data[i] = invisible ? base : UInt8((19*Int(base)+Int(data[i]))/20)
      }
      for i in depth.metres.indices where invisible || draw() < 0.65 {
        depth.metres[i] = prior.metres[i]
      }
    }
    var output = data
    for i in data.indices {
      let a = Int(data[i]), b = Int(data[max(0,i-1)]), c = Int(data[min(data.count-1,i+1)])
      let value = (Double(b+6*a+c)/8)*(style == .dark ? 0.06 : gain)
      output[i] = UInt8(clamping:Int(value)+Int(draw()*7)-3)
    }
    let estimate = reported(w,t)
    depth.camera = estimate
    depth.positionBound = nil
    for j in depth.metres.indices {
      let d = depth.metres[j]
      depth.metres[j] = d >= 0.15 && d <= 5 && draw() >= 0.05 ? d * Float(0.988+0.024*draw()) : .nan
    }
    return (InspectionImage(pose:estimate,time:t,luma:output), depth)
  }
}
