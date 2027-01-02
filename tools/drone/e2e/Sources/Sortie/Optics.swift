import COptics
import DroneKit
import DroneSimulated
import Foundation

enum Effect: String, CaseIterable {
  case blur, rolling, exposure, noise
}

struct SensorReading: Codable {
  var shutterMS, readoutMS, gain, light, smearPixels, skewPixels, mean: Double
  var noise: Bool
}

struct VirtualCamera {
  let seed: UInt64
  private(set) var disabled: Set<Effect>
  private var previous: (Pose, Double)?
  private var history = IndoorHistory()
  private var adaptation = 1.0
  private var sequence: UInt32 = 0

  init(seed: UInt64, without: String = "") throws {
    self.seed = seed
    disabled = []
    if !without.isEmpty {
      for word in without.split(separator: ",", omittingEmptySubsequences: false) {
        guard let feature = Effect(rawValue: String(word)) else {
          throw DroneFailure.refused("Unknown camera option")
        }
        disabled.insert(feature)
      }
    }
  }

  // Camera-only projection. World pose and renderer Z never leave the sensor.
  private func transform(_ current: Pose, previous old: Pose) -> [Float] {
    let axes = [P(1, 0, 0), P(0, -1, 0), P(0, 0, -1)]
    let columns = axes.map(current.rotate) + [current.position - old.position]
    return axes.map(old.rotate).flatMap { row in columns.map { Float((row * $0).sum()) } }
  }

  mutating func expose(_ image: SpinScan.Keyframe, outdoor: Bool = false, dim: Bool = false) throws
    -> (CameraFrame, SensorReading)
  {
    var frame = image.picture
    let pose = image.depth.camera
    let w = frame.width
    let h = frame.height
    let lens = frame.lens
    let dt = previous.map { frame.time - $0.1 } ?? 0.1
    guard (2...4096).contains(w), (2...4096).contains(h), frame.time.isFinite, frame.time >= 0,
      dt.isFinite, dt >= 0.001, let pixels = frame.rgb, pixels.count == w * h * 3,
      image.depth.width == w, image.depth.height == h, image.depth.metres.count == w * h,
      (0.1...8).contains(lens.fx), (0.1...8).contains(lens.fy),
      (0...1).contains(lens.cx), (0...1).contains(lens.cy),
      pose.position.norm < 10000, abs((pose.rotation * pose.rotation).sum() - 1) < 0.001,
      image.depth.metres.allSatisfy({ $0.isFinite && $0 >= 0 && ($0 == 0 || $0 >= 0.0001) })
    else { throw DroneFailure.refused("Bad camera input") }
    // Explicit assumptions, not Neo 2 calibration. See the camera table in README.
    let shutter = Trial.value(dim ? "shutter_dim" : outdoor ? "shutter_daylight" : "shutter_room")
    let readout = disabled.contains(.rolling) ? 0.0 : Trial.value("readout")
    let light = dim ? Trial.value("dim_light") : 1.0
    let gain = disabled.contains(.exposure) ? 1 : adaptation
    let noise = !disabled.contains(.noise)
    let indoor = w == 480 && h == 270 && !outdoor && Trial.int("legacy_picture") == 0
    let photons = Trial.value("white") * (indoor ? Trial.value("indoor_signal") : 1)
    let optics = Optics(
      w: Int32(w), h: Int32(h), fx: Float(lens.fx * Double(w)), fy: Float(lens.fy * Double(h)),
      cx: Float(lens.cx * Double(w)), cy: Float(lens.cy * Double(h)),
      exposure: disabled.contains(.blur) ? 0 : Float(shutter), readout: Float(readout),
      dt: Float(dt), light: Float(light), gain: Float(gain),
      seed: UInt32(truncatingIfNeeded: seed) &+ sequence &* 2_654_435_761, noise: noise ? 1 : 0,
      white: Float(photons), readNoise: Float(Trial.value("read_noise")))
    var rgb = [UInt8](repeating: 0, count: pixels.count)
    var gray = [UInt8](repeating: 0, count: w * h)
    let m = transform(pose, previous: previous?.0 ?? pose)
    let stats = exposeRGB(optics, m, image.depth.metres, pixels, &rgb, &gray)
    // The empirical comparison was at 480×270 indoors. Meter the original
    // signal so the optical exposure loop is identical in both replays.
    if indoor && noise {
      history.update(rgb: &rgb, gray: &gray, motion: Double(stats.frameMotion), dt: dt)
    } else {
      history = IndoorHistory()
    }
    if indoor {
      indoorPicture(Int32(w), Int32(h), Int32(Trial.int("tone_radius")),
        Float(Trial.value("tone_floor")), Float(Trial.value("tone_detail")),
        Float(Trial.value("tone_contrast")), &rgb, &gray)
    }
    frame.rgb = rgb
    frame.luma = gray
    let mean = Double(stats.mean)
    let target = min(4, max(0.5, gain * pow(Trial.value("gain_target") / max(mean, 1), 2)))
    adaptation += (target - adaptation) * (1 - exp(-dt / Trial.value("gain_tau")))
    previous = (pose, frame.time)
    sequence &+= 1
    return (
      frame,
      SensorReading(
        shutterMS: 1000 * shutter, readoutMS: 1000 * readout, gain: gain, light: light,
        smearPixels: Double(stats.smear), skewPixels: Double(stats.skew), mean: mean, noise: noise)
    )
  }
}

/// Simulated temporal denoising before nonlinear local contrast. History
/// belongs to the sensor alone. No rendered motion reaches the tracker.
struct IndoorHistory {
  private var luma = [UInt8]()
  private var color = [UInt8]()

  mutating func update(rgb: inout [UInt8], gray: inout [UInt8], motion: Double, dt: Double) {
    let fraction = max(0, 1 - motion / Trial.value("still_motion"))
    let weight = Int((256 * Trial.value("still_weight") * fraction).rounded())
    let delta = Trial.int("still_delta")
    if weight > 0, dt < 1.5 / Trial.value("video_hz"), gray.count == luma.count {
      func blend(_ a: UInt8, _ b: UInt8) -> UInt8 {
        UInt8(((256 - weight) * Int(a) + weight * Int(b) + 128) / 256)
      }
      for i in gray.indices where abs(Int(gray[i]) - Int(luma[i])) <= delta {
        gray[i] = blend(gray[i], luma[i])
        for j in (3 * i)..<(3 * i + 3) { rgb[j] = blend(rgb[j], color[j]) }
      }
    }
    luma = gray
    color = rgb
  }
}
