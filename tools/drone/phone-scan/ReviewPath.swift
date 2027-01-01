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
      [13.7,-s,0.88,0.15,0.60,0.35],[14.8,0,0.82,min(1.08,half+0.17),0.1,1.45]]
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

extension ReviewPath {
  // Pad-relative sensor envelope from the simulator's bias, drift and
  // scale contract. No true camera position enters the inspection.
  func error(_ p: ReviewPoint, at time: Double) -> Double {
    let drift = hypot(0.0007*time,0.3*(0.006+0.0007*time))
    return (drift + 0.02*reviewLength(p))/0.98
  }
}

struct SimulatedInspection {
  let review: LaunchInspection
  let times: [Double]
  let body, geometry, witnessed: Set<Int>
  let usable, count: Int
  let alarm: Int
  let stopped: Bool
  let worst: Double
  let terminal: LaunchInspection.State

  static func run(_ w: SimulatedWorld, _ c: LaunchReviewContext, path: ReviewPath,
    pictures: Bool, start: Double = 0, samples: Int = 1) -> Self {
    precondition(samples == 1 || samples == 3)
    let check = LaunchInspection(c)
    var frames = [InspectionImage]()
    var depths = [DepthView]()
    var times = [Double]()
    let ticks = Int((path.duration*5).rounded())*samples
    var last: ReviewPoint?
    var stopped = false
    for i in 0...ticks {
      let t = (Double(i)/Double(samples))*path.duration/Double(ticks/samples)
      let p = path.pose(t).position+w.launch.position
      if let last, w.boxes.dropFirst().contains(where: {
        $0.intersects(from:last,to:p,halfExtents:.init(repeating:0.085))
      }) { stopped = true; break }
      last = p
      let (image,depth) = path.image(w,t)
      frames.append(image)
      depths.append(depth)
      times.append(t)
    }
    let indexes = stride(from:0,to:frames.count,by:samples)
    let detector = indexes.map { frames[$0] }
    var alarms = InspectionAlarm.detect(detector, half:path.half,top:path.top)
    if !pictures {
      alarms += InspectionAlarm.depthAlarm(detector,indexes.map { depths[$0] },half:path.half,top:path.top)
    }
    var flags = 0
    for hit in alarms { flags |= 1 << hit.kind.rawValue }
    var body = Set<Int>(), geometry = Set<Int>(), witnessed = Set<Int>()
    var worst = 0.0
    for (i,f) in frames.enumerated() {
      let p = f.pose.position
      let error = path.error(p,at:f.time)
      worst = max(error,worst)
      // Ideal-frustum diagnostic without lighting, objects or inferred evidence.
      // Never used by observe(), the button, or the guard interface.
      for j in check.points.indices where !geometry.contains(j) {
        let target = check.points[j]
        if reviewLength(target-p)+error <= 1.75 && f.pixel(target,border:8) != nil {
          geometry.insert(j)
        }
      }
      check.observe(time:start+f.time,phone:p,error:error,sharpAndLit:f.usable,objection:false) { target in
        guard let j = f.pixel(target,border:8), (32...246).contains(f.luma[j]) else { return false }
        let z = ((target-p)*f.look).sum()
        let margin = error+0.01
        if z < 0.15 || margin*128/z >= Double(min(j%256,255-j%256,j/256,191-j/256)) { return false }
        // A view of a centre for the person's benefit only. Actual foreground
        // in the depth neighbourhood vetoes even a plausible photo match.
        if !pictures {
          let d = depths[i]
          let x = (j%256)*d.width/256
          let y = (j/256)*d.height/192
          var good = 0
          for dy in -1...1 {
            for dx in -1...1 {
              let range = Double(d.metres[(y+dy)*d.width+x+dx])
              if !range.isFinite { continue }
              if range*0.96 <= z+margin { return false }
              good += 1
            }
          }
          if good >= 8 { return true }
        }
        for gap in (1...samples).reversed() {
          if InspectionImage.backgroundVisible(frames,i,j,z+margin,gap) { return true }
        }
        return false
      }
    }
    body = check.passed
    witnessed = check.viewed
    if stopped { check.invalidate(.touched) }
    if flags != 0 { check.invalidate(.objection) }
    let terminal = check.state(at:start+path.duration)
    return Self(review:check,times:times,body:body,geometry:geometry,witnessed:witnessed,
      usable:frames.filter(\.usable).count,count:frames.count,alarm:flags,stopped:stopped,
      worst:worst,terminal:terminal)
  }
}

extension InspectionImage {
  // Is the operator looking at a recognisable patch beyond the AR reticle?
  // Require the same patch on both sides, separated from nearer competing
  // matches. This sparse, fallible test cannot certify space along a ray.
  static func backgroundVisible(_ frames: [Self], _ i: Int, _ j: Int, _ distance: Double, _ gap: Int) -> Bool {
    guard i>=gap, i+gap<frames.count, frames[i-gap].usable, frames[i+gap].usable else { return false }
    let f = frames[i], a = frames[i-gap], b = frames[i+gap]
    let ray = f.ray(j%256,j/256)
    let baseline = b.pose.position-a.pose.position
    let sideways = baseline - ray*((ray*baseline).sum()/(ray*ray).sum())
    guard reviewLength(sideways) >= 0.05 else { return false }
    let offsets = [-770,-768,-766,-3,0,3,766,768,770]
    let patch = offsets.map { Int(f.luma[j+$0]) }
    guard patch.max()! - patch.min()! >= 24 else { return false }
    var near = Int.max, far = Int.max
    for k in 0...48 {
      let d = k == 0 ? 100 : 8.0/Double(k)
      let target = f.pose.position + ray*d
      guard let x = a.pixel(target), let y = b.pixel(target) else { continue }
      var cost = 0
      for (l,o) in offsets.enumerated() {
        cost += abs(patch[l]-Int(a.luma[x+o])) + abs(patch[l]-Int(b.luma[y+o]))
      }
      if d > distance+0.10 { far = min(far,cost) } else { near = min(near,cost) }
    }
    return far < 216 && near != Int.max && near > far+108
  }
}
