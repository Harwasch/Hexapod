import Foundation
import Testing
@testable import DroneKit

/// A still aircraft whose camera tilts: one fix every 50 ms, proofs on demand.
private struct Watch {
  var w = PlaceWitness(), t = 10.0, x = 0.0, tilt = 0.0, mark: UInt64 = 0
  mutating func wait(_ seconds: Double, tilting rate: Double = 0) {
    for _ in 0..<Int((seconds * 20).rounded()) {
      t += 0.05
      tilt += rate * 0.05
      w.fly(t, [x, 0, 0], bound: 0.03, yaw: 0, pitch: tilt)
    }
  }
  /// What a picture of now answers, unless told otherwise.
  mutating func ask(x dx: Double = 0, tilt: Double? = nil, limit: Double = 0.05, age: Double = 0, mark old: UInt64? = nil) -> Double? {
    mark += 1
    return w.add(PlaceProof(position: [x + dx, 0, 0], yaw: 0, pitch: tilt ?? self.tilt, horizontalLimit: limit,
      verticalLimit: limit, pictureTime: t - age, pictureID: old ?? mark), now: t)
  }
}

@Test func placeNeedsThreeViewsThatReallyMoved() {
  var a = Watch()
  a.wait(1)
  var got = [a.ask()]
  for _ in 0..<2 { a.wait(1, tilting: 0.15); got.append(a.ask()) }
  #expect(got == [nil, nil, 0.05] && a.w.confirms(at: a.t))
  // The running position may be wrong by the limit and by what they differ.
  var far = Watch()
  far.wait(1)
  var open = [far.ask(x: 0.12, limit: 0.15)]
  for _ in 0..<2 { far.wait(1, tilting: 0.15); open.append(far.ask(x: 0.02, limit: 0.15)) }
  #expect(open[1] == nil && open[2].map { abs($0 - 0.27) < 1e-9 } == true, "\(open)")
  // The same view may be right, but it proves nothing new.
  var still = Watch()
  for _ in 0..<20 { still.wait(1); #expect(still.ask() == nil) }
  #expect(!still.w.confirms(at: still.t) && still.w.against == nil)
  // Three quick ones are not spread over time.
  var quick = Watch()
  quick.wait(1)
  for _ in 0..<3 { quick.wait(0.4, tilting: 0.5); #expect(quick.ask() == nil) }
}

@Test func placeRefusesWhatNoCameraHereCouldSee() {
  // A frozen picture cannot follow the tilt.
  var frozen = Watch()
  for _ in 0..<6 { frozen.wait(1, tilting: 0.15); #expect(frozen.ask(tilt: 0) == nil) }
  #expect(!frozen.w.confirms(at: frozen.t))
  // Another room, or a wrong answer. Two of them speak against the place.
  var wrong = Watch()
  wrong.wait(1)
  _ = wrong.ask(x: 0.3)
  #expect(wrong.w.against == nil)
  wrong.wait(1, tilting: 0.15)
  _ = wrong.ask(x: 0.3)
  #expect(wrong.w.against.map { abs($0 - 0.3) < 0.01 } == true)
  // Three good ones clear that again.
  for _ in 0..<3 { wrong.wait(1, tilting: 0.15); _ = wrong.ask() }
  #expect(wrong.w.against == nil && wrong.w.confirms(at: wrong.t))
  // One wrong answer ends the confirmation at once.
  wrong.wait(1, tilting: 0.15)
  _ = wrong.ask(x: 0.3)
  #expect(!wrong.w.confirms(at: wrong.t))
}

@Test func placeRefusesOldRepeatedAndWideProofs() {
  for what in ["good", "repeated", "late", "wide", "gap", "lost"] {
    var a = Watch(), got = 0
    a.wait(5)
    for i in 0..<5 {
      a.wait(what == "gap" ? 11 : 1, tilting: what == "gap" ? 0.15 / 11 : 0.15)
      if what == "lost" { a.w.lost(); a.wait(0.1) }
      if a.ask(limit: what == "wide" ? 0.16 : 0.15, age: what == "late" ? 3.1 : 0, mark: what == "repeated" && i > 0 ? 1 : nil) != nil { got += 1 }
    }
    #expect((got > 0) == (what == "good"), "\(what): \(got)")
  }
  // And what was confirmed counts for ten seconds.
  var a = Watch()
  for _ in 0..<3 { a.wait(1, tilting: 0.15); _ = a.ask() }
  #expect(a.w.confirms(at: a.t + 9.9) && !a.w.confirms(at: a.t + 10.1))
}

@Test func slowSumStaysInsideItsLimits() {
  func run(_ s: inout SlowSum, _ seconds: Double, from t: Double, back: Double, confirmed: Bool = true, use: Bool = true) {
    for i in 1...Int((seconds * 20).rounded()) {
      s.add(t + Double(i) / 20, .zero, back: [back, 0, 0], noise: 0.05, confirmed: confirmed)
      if use { s.used(at: t + Double(i) / 20) }
    }
  }
  var s = SlowSum()
  run(&s, 5, from: 0, back: 0.04)
  #expect(s.speed == .zero)
  run(&s, 5, from: 0, back: 0.2, confirmed: false)
  #expect(s.speed == .zero)
  run(&s, 60, from: 10, back: 0.3)
  #expect(abs(s.speed.x - SlowSum.cap) < 1e-9)
  let full = s
  // The proofs end, the picture jumps, or nothing came for a while.
  s.add(70.05, .zero, back: [0.3, 0, 0], noise: 0.05, confirmed: false)
  #expect(s.speed == .zero)
  s = full
  s.add(70.05, [0.1, 0, 0], back: [0.3, 0, 0], noise: 0.05, confirmed: true)
  #expect(s.speed == .zero)
  s = full
  s.add(70.5, .zero, back: [0.3, 0, 0], noise: 0.05, confirmed: true)
  #expect(s.speed == .zero)
  // Nothing may steer: nothing piles up.
  s = full
  run(&s, 0.6, from: 70, back: 0.3, use: false)
  #expect(s.speed.x < 0.05)
}

/// Proofs answer for the steering before their picture, not for what came
/// while the search ran, and never for less than their own limit.
@Test func placeCoversOnlyWhatItsPictureShows() {
  var b = BlindSteering()
  for i in 1...60 { b.add([0.01, 0, 0]); b.mark(Double(i) / 20) }
  var wide = b
  b.cover(0.05, until: 2)
  #expect(abs(b.most - 0.25) < 1e-9)
  // The next answer rests on a picture that is older than this moment too.
  b.cover(0.05, until: 2.5)
  #expect(abs(b.most - 0.15) < 1e-9)
  wide.cover(0.7, until: 3)
  #expect(abs(wide.most - 0.6) < 1e-9)
}
