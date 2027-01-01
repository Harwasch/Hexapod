import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneSupport
@testable import DroneExplore

// Native planar target. Render measurements from physical poses before
// perturbing the reported camera, intrinsics or depth. No identity labels.
let nativeLens = Lens(fx: 1414.0 / 1920, fy: 1414.0 / 1440, cx: 0.5, cy: 0.5, calibrated: true)
private func target(_ index: Int, seed: Int, texture: Bool = true, span: Double? = nil,
                    z: Double = 2, count: Int = 7) -> SpinScan.Keyframe {
  let w = 1920, h = 1440
  let shift = span.map { $0 * 1414 / z * Double(index) / Double(count-1) } ?? Double([0,1,2,3,2,1,0][index]*40)
  var luma = [UInt8](repeating: 128, count: w*h)
  var state = UInt64(seed * 23 + index)
  for j in luma.indices {
    let x = j % w
    let y = j / w
    var id = UInt32((x + Int(shift.rounded())) / 3 + 8192 * (y / 3) + seed * 711)
    id = (id ^ (id >> 7)) &* 0x9e37_79b9
    id = (id ^ (id >> 16)) &* 0x85eb_ca6b
    state = state &* 6364136223846793005 &+ 1
    let b = texture ? 25 + Int((id >> 24) % 205) : 128
    luma[j] = UInt8(b + Int((state >> 32) % 7) - 3)
  }
  let cam = SimulatedWorld.pose(at: [shift*z/1414,0,0], yaw: 0)
  let picture = CameraFrame(time: Double(index)/2, width: w, height: h, luma: luma, lens: nativeLens)
  var values = [Float](repeating: Float(z), count: 256*192)
  for i in values.indices {
    state = state &* 6364136223846793005 &+ 1
    values[i] *= Float(1 + 0.012 * (Double(state >> 32) / 2147483648 - 1))
  }
  return .init(picture: picture, depth: DepthView(time: picture.time, width: 256, height: 192, metres: values, lens: nativeLens, camera: cam, relativeError: 0.02))
}

@Test func nativeBiasAttacks() throws {
  let runs = Int(ProcessInfo.processInfo.environment["PHONE_STRESS"] ?? "1")!
  var results = [String: [Double]]()
  for seed in 1...runs {
    let physical = (0..<7).map { target($0, seed: seed) }
    let tap = physical.last!
    let pad = P(0,0,-2)
    // A nominal phone without qualified calibration cannot claim these limits.
    let blind = SpinFit.register(Array(physical.dropLast()), placement: tap, pad: pad)
    #expect(blind.allSatisfy { $0.depth.launchBound == nil })
    for attack in ["clean", "scale1", "scale2", "drift", "loop", "focal", "bias", "combined", "held"] {
      var frames = physical
      for i in frames.indices {
        var d = frames[i].depth
        let t = Double(6-i)
        if ["scale1","scale2","combined"].contains(attack) {
          d.camera.position *= attack == "scale1" ? 1.01 : 1.02
        }
        if ["drift","combined"].contains(attack) {
          d.camera.position += t * P(0.002,-0.001,0.0005)
          d.camera.rotation = [0,sin(t*0.0005),0,cos(t*0.0005)]
        }
        if attack == "loop" && i == 0 || attack == "held" && i == 4 {
          d.camera.position.x += 0.32
        }
        if attack == "focal" || attack == "combined" {
          d.lens.fx *= 1.01
          d.lens.fy *= 1.01
          frames[i].picture.lens = d.lens
        }
        if attack == "bias" || attack == "combined" {
          d.metres = d.metres.map { $0 * 1.01 }
        }
        frames[i].depth = d
      }
      let ref = frames.removeLast()
      let fit = SpinFit.register(frames, placement: ref, pad: pad, calibration: .stress)
      var ratios = [Double]()
      for i in fit.indices {
        guard let b = fit[i].depth.launchBound else { continue }
        #expect(i != 4)
        if attack == "held" || attack == "loop" { #expect(i != 0 && attack != "held") }
        let reported = fit[i].depth.camera, truth = physical[i].depth.camera
        var worst = 0.0
        for dx in [-1.0,1] {
          for dz in [-1.0,1] {
            for dy in [-1.0,2.32] {
              let p = pad + P(dx,dy,dz)
              let q = reported.position + reported.rotateRay(p - truth.position)
              worst = max(worst,SpinRegistration.length(q - p))
            }
          }
        }
        ratios.append(worst/b)
        print("stress",attack,seed,i,worst,b,worst/b)
      }
      if attack == "clean" { #expect(!ratios.isEmpty) }
      results[attack,default: []] += ratios
    }
  }
  for (attack,rs) in results.sorted(by: { $0.key < $1.key }) {
    let outside = rs.filter { $0 > 1 }.count
    print("coverage",attack,rs.count,outside,rs.max() ?? -1)
    #expect(outside*100 <= rs.count && (rs.max() ?? 0) <= 2)
  }
}
