import CTracking
import DroneKit

/// Offline phone measurements, deliberately separate from live tracking.
public final class PhoneStereo {
  private let state = dt_phone_create()
  private var last = -Double.infinity
  public init() {}
  deinit { dt_phone_free(state) }

  public func read(_ picture: CameraFrame, camera: Pose) -> DepthView? {
    let f = picture
    guard f.time.isFinite, f.time > last, f.lens.calibrated,
      let lens = f.lens.checked(f.width, f.height, count: f.luma.count),
      let pose = camera.checked
    else { return nil }
    last = f.time
    var values = [Float](repeating: 0, count: 64 * 36)
    var warnings = values
    let sigma = dt_phone_read(state, lens, f.luma, pose, f.time, &values, &warnings)
    let good = sigma > 0 && sigma <= 0.25
    if !good { values = Array(repeating: 0, count: values.count) }
    var d = DepthView(
      time: f.time, width: 64, height: 36, metres: values, lens: f.lens, camera: camera,
      relativeError: good ? sigma : 0.25)
    for i in warnings.indices where warnings[i] > 0 && warnings[i] <= 12 {
      let u = ((Double(i % 64) + 0.5) / 64 - f.lens.cx) / f.lens.fx
      let v = (f.lens.cy - (Double(i / 64) + 0.5) / 36) / f.lens.fy
      d.warnings.append(SIMD3(u, v, -1) * Double(warnings[i]))
    }
    return d
  }
}
