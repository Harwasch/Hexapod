// Offline test instrumentation. A candidate is a reason to stop, never a range.
import DroneKit
import Foundation

typealias ReviewPoint = SIMD3<Double>
func reviewLength(_ v: ReviewPoint) -> Double { (v * v).sum().squareRoot() }

struct InspectionImage {
  let pose: Pose
  let time: Double
  let luma: [UInt8]
  let right, down, look: ReviewPoint
  let usable: Bool
  static let lens = Lens(fx: 0.5, fy: 128.0 / 192, cx: 0.5, cy: 0.5, calibrated: true)

  init(pose: Pose, time: Double, luma: [UInt8]) {
    self.pose = pose
    self.time = time
    self.luma = luma
    let q = pose.rotation
    let x = q.x, y = q.y, z = q.z, w = q.w
    right = [1-2*(y*y+z*z), 2*(x*y+w*z), 2*(x*z-w*y)]
    down = -ReviewPoint(2*(x*y-w*z), 1-2*(x*x+z*z), 2*(y*z+w*x))
    look = -ReviewPoint(2*(x*z+w*y), 2*(y*z-w*x), 1-2*(x*x+y*y))
    var lit = 0, sharp = 0
    if luma.count == 256*192 {
      for j in stride(from: 257, to: luma.count-257, by: 7) {
        if (32...246).contains(luma[j]) {
          lit += 1
          if max(abs(Int(luma[j-1])-Int(luma[j+1])),
            abs(Int(luma[j-256])-Int(luma[j+256]))) >= 16 { sharp += 1 }
        }
      }
    }
    usable = lit >= 4150 && sharp >= 25
  }

  func ray(_ x: Int, _ y: Int) -> ReviewPoint {
    look + right*((Double(x)-127.5)/128) + down*((Double(y)-95.5)/128)
  }

  func pixel(_ p: ReviewPoint, border: Int = 5) -> Int? {
    let v = p - pose.position
    let z = (v*look).sum()
    guard z > 0.06 else { return nil }
    let u = 128 + 128*(v*right).sum()/z
    let t = 96 + 128*(v*down).sum()/z
    guard u >= Double(border), u < Double(256-border),
      t >= Double(border), t < Double(192-border) else { return nil }
    return Int(t)*256 + Int(u)
  }
}

struct InspectionAlarm {
  enum Kind: Int { case parallax, line, change, depth }
  let kind: Kind
  let frame, pixel: Int

  // Compare the same appearance hypothesis in both neighbours. Compete
  // against the full far search, including an effectively infinite wall.
  static func detect(_ frames: [InspectionImage], half: Double, top: Double) -> [Self] {
    guard frames.count >= 3 else { return [] }
    var hits = [Self]()
    for i in 1..<(frames.count-1) where frames[i].usable {
      let f = frames[i], a = frames[i-1], b = frames[i+1]
      guard a.usable && b.usable, reviewLength(a.pose.position-b.pose.position) >= 0.055 else { continue }
      var groups = [[Int](), [Int]()]
      for y in stride(from: 16, through: 160, by: 24) {
        for x in stride(from: 16, through: 224, by: 24) {
          var strongest = [28,36], at = [0,0]
          for v in stride(from: y, to: y+20, by: 2) {
            for u in stride(from: x, to: x+20, by: 2) {
              let j = v*256+u
              let dx = abs(Int(f.luma[j+1])-Int(f.luma[j-1]))
              let dy = abs(Int(f.luma[j+256])-Int(f.luma[j-256]))
              if min(dx,dy) > strongest[0] { strongest[0] = min(dx,dy); at[0] = j }
              if max(dx,dy) > strongest[1] { strongest[1] = max(dx,dy); at[1] = j }
            }
          }
          for type in 0...1 where at[type] != 0 {
            let j = at[type]
            let dir = f.ray(j%256,j/256)
            let step = abs(Int(f.luma[j+1])-Int(f.luma[j-1])) > abs(Int(f.luma[j+256])-Int(f.luma[j-256])) ? 1 : 256
            let tangent = step == 1 ? 256 : 1
            if type == 1 {
              // Long silhouette with coherent contrast. A near match must
              // keep the edge while the background prediction loses it.
              let contrast = Int(f.luma[j+step])-Int(f.luma[j-step])
              var support = 0
              for k in -4...4 {
                let l = j + 3*k*tangent
                let d = Int(f.luma[l+step])-Int(f.luma[l-step])
                if d*contrast > 0 && abs(d) >= 18 { support += 1 }
              }
              if support < 7 { continue }
            }
            let offsets = type == 0 ? [-770,-768,-766,-3,0,3,766,768,770] :
              [-step,step,-3*step,3*step,-2*tangent-step,-2*tangent+step,2*tangent-step,2*tangent+step]
            func diff(_ other: InspectionImage, _ l: Int) -> Int {
              var sum = 0
              for k in offsets { sum += abs(Int(f.luma[j+k])-Int(other.luma[l+k])) }
              return sum
            }
            var near = Int.max, far = Int.max
            for inverse in 0...48 {
              let p = f.pose.position + dir * (inverse == 0 ? 100 : 8.0/Double(inverse))
              guard let u = a.pixel(p), let v = b.pixel(p) else { continue }
              let cost = diff(a,u)+diff(b,v)
              if max(abs(p.x),abs(p.z)) < half-0.06 && p.y > 0.10 && p.y < top-0.06 {
                near = min(near,cost)
              } else { far = min(far,cost) }
            }
            if near < 12*offsets.count*2 && far != Int.max && far > near + 16*offsets.count {
              groups[type].append(j)
            }
          }
        }
      }
      for type in 0...1 {
        let threshold = type == 0 ? 3 : 2
        for j in groups[type] {
          let neighbours = groups[type].filter {
            abs($0%256-j%256) <= 52 && abs($0/256-j/256) <= 52
          }
          if neighbours.count >= threshold {
            hits.append(Self(kind: type == 0 ? .parallax : .line, frame: i, pixel: j))
          }
        }
      }
    }
    // Placement and second look are both actual pictures. No clean plate.
    let first = frames[0]
    if first.usable {
      for i in 1..<frames.count where frames[i].usable && frames[i].look.y < -0.65 {
        let f = frames[i]
        var changes = [Int]()
        for x in -4...4 {
          for z in -4...4 {
            let p = ReviewPoint(Double(x)*0.045,-0.032,Double(z)*0.045)
            guard let j = first.pixel(p), let k = f.pixel(p) else { continue }
            var delta = 255
            for dy in -2...2 {
              for dx in -2...2 {
                delta = min(delta,abs(Int(f.luma[k])-Int(first.luma[j+dy*256+dx])))
              }
            }
            if delta > 36 { changes.append(k) }
          }
        }
        if changes.count >= 8 {
          hits += changes.map { Self(kind: .change, frame: i, pixel: $0) }
        }
      }
    }
    return hits
  }
}

extension InspectionAlarm {
  static func depthAlarm(_ frames: [InspectionImage], _ depths: [DepthView], half: Double, top: Double) -> [Self] {
    var hits = [Self]()
    for (i,d) in depths.enumerated() {
      for j in d.metres.indices {
        let z = Double(d.metres[j])
        guard z.isFinite && z > 0 else { continue }
        let x = Int((Double(j%d.width)+0.5)*256/Double(d.width))
        let y = Int((Double(j/d.width)+0.5)*192/Double(d.height))
        let p = d.camera.position + frames[i].ray(x,y)*z
        let e = 0.04 + 0.045*z
        // Only the floor band is handled by pad support. No floor vote.
        if p.y > 0.04 && p.y <= top+e && max(abs(p.x),abs(p.z)) <= half+e {
          hits.append(Self(kind:.depth,frame:i,pixel:y*256+x))
          if hits.count >= 512 { return hits }
        }
      }
    }
    return hits
  }
}
