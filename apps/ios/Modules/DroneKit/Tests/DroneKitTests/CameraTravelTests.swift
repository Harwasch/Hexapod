import Testing
@testable import DroneKit

@Test func cameraTravelDriftMustStopBeforeWall() {
  for interval in [0.1, 0.51] {
    for speed in [0.07, 0.08, 0.09] {
      for gain in [0.0, -1, 1] {
        var f = Fixture()
        f.prime()
        f.wish.phase = .hover
        f.pose.error = 0.02
        f.pose.velocityError = 0.02
        f.telemetry.velocity = [speed,0,0]
        var landed = false
        for i in 0...120 {
          let time = Double(i) / 20
          let capture = (time / interval).rounded(.down) * interval
          f.pose.body?.position.x = speed * capture
          f.pose.velocity = [gain * speed,0,0]
          let d = f.step(time, at: capture)
          if d.action == .land {
            #expect(time <= 4.5)
            landed = true
            break
          }
        }
        #expect(landed == (gain != 1), "dt \(interval), speed \(speed), camera gain \(gain)")
      }
    }
  }
}

@Test func cameraTravelInBinNoiseDoesNotBuildUp() {
  var f = Fixture()
  f.prime()
  f.pose.velocity = [0.01,0,0]
  for i in 0...600 {
    let d = f.step(Double(i)/10)
    #expect(d.reason != .stale && !d.landing)
  }
}
