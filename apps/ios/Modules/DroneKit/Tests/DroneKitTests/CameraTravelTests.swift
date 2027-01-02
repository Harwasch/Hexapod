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
        // Lost position now holds in proved air before LAND. It still has
        // to stop at once and be down before the wall.
        f.space.halfWidth = 1.5
        var landed = false, held: Double?
        for i in 0...200 {
          let time = Double(i) / 20
          let capture = (time / interval).rounded(.down) * interval
          f.pose.body?.position.x = speed * capture
          f.pose.velocity = [gain * speed,0,0]
          let d = f.step(time, at: capture)
          if d.reason == .stale { held = held ?? time }
          if held != nil { #expect(d.sticks == .neutral) }
          if d.action == .land, gain == 1 {
            // Honest camera, no answer to steering: only once the hover
            // has lost its place by half a metre.
            #expect(speed * time > 0.5)
            break
          }
          if d.action == .land {
            #expect((held ?? 9) <= 4.5)
            #expect(speed * (time + 1 / 0.35 + 0.25) + 0.15 < 1.5)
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
