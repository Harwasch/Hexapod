import Foundation
import Testing
@testable import DroneKit

// Taken over from the separate review with its seeds unchanged. Another start
// of the seeds comes from DRONE_SEEDS, and then only contacts are printed.
private let fresh = ProcessInfo.processInfo.environment["DRONE_SEEDS"].flatMap { UInt64($0) } ?? 0
private typealias V = SIMD3<Double>
private struct Rng { var s: UInt64
  mutating func n() -> Double { s = s &* 6364136223846793005 &+ 1442695040888963407; return Double((s ^ (s >> 29)) >> 11) * 0x1p-53 }
  mutating func pm() -> Double { 2*n() - 1 } }
/// A square room with its own far walls. Ground is unknown, clear or blocked.
private struct Room: FreeSpace {
  var lo: V, hi: V, seen = 0.0, ground = 0, fast = 0.3, refuse = false
  var ceiling: Double? { 5 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { fast }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft { ground == 0 ? .unknown : ground == 1 ? .clear(surfaceHeight: -1, seenAt: seen) : .blocked }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    let q = p + u*limit
    if refuse && limit > 0.02 && abs(u.y) < 0.5 { return 0 }
    for i in [0, 2] where min(p[i], q[i]) - h[i] <= lo[i] || max(p[i], q[i]) + h[i] >= hi[i] { return 0 }
    return limit } }
private func square(_ w: Double) -> Room { Room(lo: [-w,-1,-w], hi: [w,5,w]) }
/// Sway bound, scale, rounding, delay and dropouts as in the simulator's readings. Seed 0 is ideal but rounded.
private struct Radio {
  var r: Rng, seed: UInt64, scale = 1.0, phase = 0.0, yb = 0.0, last: Telemetry?, lastAt = -1.0, queue: [(Double, Double, Telemetry)] = []
  init(_ seed: UInt64) { self.seed = seed; r = Rng(s: seed*7919 + 13); for _ in 0..<5 { _ = r.n() }
    if seed > 0 { scale = 1 + 0.09*r.pm(); phase = r.pm()*Double.pi; yb = 2*r.pm() } }
  mutating func put(_ t: Double, v: V, h: Double, _ base: Telemetry) {
    var x = base, u = v*scale, d = 0.0, yaw = 0.0, high = h
    if seed > 0 {
      let drop = r.pm() < -0.97, late = r.pm() < -0.96
      d = 0.040 + 0.015*r.pm() + (late ? 0.22 + 0.10*r.pm() : 0)
      yaw = Double.pi/180*(yb + 4*sin(phase + t/37) + 0.12*r.pm())
      for i in 0..<3 { u[i] += 0.025*sin(phase + t/23 + Double(i)*2) + 0.015*r.pm() }
      high += 0.07*sin(phase + t/32) + 0.02*r.pm() - 0.07*sin(phase)
      if x.motorsOn == false { u = .zero; high = h }
      if drop { return } }
    for i in 0..<3 { u[i] = (u[i]*10).rounded()/10 }
    (x.receivedAt, x.height) = (t + d, (high*10).rounded()/10)
    let c = cos(yaw), q = sin(yaw)
    (x.velocity, x.attitude) = ([u.x*c + u.z*q, u.y, -u.x*q + u.z*c], [0, yaw, 0])
    queue.append((t + d, t, x)); queue.sort { $0.0 < $1.0 } }
  mutating func get(_ t: Double) -> Telemetry? { while let f = queue.first, f.0 <= t + 1e-9 { queue.removeFirst(); if f.1 > lastAt { lastAt = f.1; last = f.2 } }; return last } }
private struct Cfg {
  var w = 9.0, start = 1.5, sink = 0.25, seed: UInt64 = 0, seconds = 60.0, world = false, ground = 0, twin = false, hasProofs = false, hidden = 0.0
  var wind: (Double, Double?, Double?) -> V = { _, _, _ in .zero }   // since lift, since hover, since LAND
  var camera: (Double?, V) -> V = { _, _ in .zero }                  // since hover, added to the camera's place
  var shown = true, blind = false
  var lost: (Double) -> Bool = { _ in false }                       // since hover
  var wish: (Double, V) -> FlightWish = { _, _ in .init(phase: .hover) }
  var refuse: (Double) -> Bool = { _ in false }
  var wide: Double? }                                              // the room before the hover
private struct Out { var lifted = false, over = 0.0, seed = 0, hover = -1.0, land = -1.0, contact = -1.0, phase = "", far = 0.0, farthest = 0.0, top = V.zero, down = false, unpaid = 0.0, unpaidAt = -1.0, after = -1.0, trusted = 0, steer = 0, p = V.zero, blindDrift = 0.0, leaps = 0, room = 0.0, wished = 0, refused = 0, flownTo = -9.0 }
private func profile(_ world: Bool) -> DroneProfile {
  var p = testProfile; p.wind = 0.45
  if world { p.halfExtents = [0.14, 0.06, 0.14]; p.fullStick = .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32, takeOffSeconds: 2.3) }
  else { p.fullStick?.takeOffExcursion = 1.32; p.fullStick?.takeOffSeconds = 2.3 }
  p.flightSeconds = 2400
  return p }
private func sortie(_ c: Cfg) -> Out {
  var c = c
  if c.seed > 0 { c.seed += fresh }
  let pr = profile(c.world), full = pr.fullStick!, half = c.world ? 0.14 : 0.1
  var f = Fixture(core: testCore(pr, draft: testDraft(rectangle(x: -30...30, z: -30...30)), padPicture: .notConnected))
  f.pose.velocityError = 0.01
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  var radio = Radio(c.seed), o = Out(), r = Rng(s: c.seed*31 + 7)
  var t = 0.0, p = V.zero, v = V.zero, lag = V.zero, lift: Double?, hover: Double?, landing: Double?, follows = false, s = Sticks.neutral
  var hist = [(Double, V, V)](), proofs: PlaceSimulator? = c.hasProofs ? PlaceSimulator(seed: c.seed + 3) : nil, leapt = false
  var n = 0
  while t < c.seconds + 3, lift != nil || t < 0.5 {
    let sinceHover = hover.map { t - $0 }
    if n % 5 == 0 {
      let state: Telemetry.Flight = lift == nil ? .grounded : hover == nil ? .takingOff : follows ? .landing : .flying
      radio.put(t, v: v, h: p.y, .init(receivedAt: t, flight: state, motorsOn: lift != nil, batteryPercent: max(40, 90 - t/24), height: p.y, velocity: .zero, attitude: .zero))
      if let x = radio.get(t) { f.telemetry = x }
      let back = hist.last { $0.0 <= t - c.hidden } ?? (t, p, v)
      let off = c.camera(sinceHover, p)
      f.pose.time = t
      f.pose.state = (c.blind && lift != nil && hover == nil) || sinceHover.map(c.lost) == true ? .lost : .locked
      f.pose.body?.position = back.1 + off - V(0, 1, 0) + (c.seed > 0 ? V(r.pm(), 0, r.pm())*0.004 : .zero)
      f.pose.velocity = back.2
      if proofs != nil { f.telemetry.gimbalPitch = proofs!.reported(f.telemetry.receivedAt)
        f.pose.place = proofs!.step(t, picture: t, at: back.1 + (c.twin ? off : .zero) - V(0, 1, 0), yaw: 0) }
      var room = square(hover == nil ? c.wide ?? c.w : c.w); room.seen = t; room.ground = lift == nil ? 1 : c.ground; room.refuse = sinceHover.map(c.refuse) == true
      let d = f.core.step(now: t, wish: sinceHover.map { c.wish($0, p) } ?? .init(phase: .hover), pose: f.pose, telemetry: f.telemetry, pictureAt: t,
        space: room, appAt: t, command: t > 0.29 && lift == nil ? .takeOff : .none, returnSeconds: 0)
      proofs?.tilt(d.gimbalPitch, 0.05)
      if d.action == .takeOff { lift = t; o.lifted = true }
      if d.action == .land { if landing == nil { landing = t }; f.core.landAccepted(at: t) }
      if let h = sinceHover, landing == nil, c.wish(h, p).velocity != .zero { o.wished += 1; if d.reason == .blocked { o.refused += 1 } else if d.reason == .explorer, d.sticks.right > 0 { o.flownTo = max(o.flownTo, p.x) } }
      s = d.sticks
      if hover != nil, landing == nil {
        let err = hypot(off.x, off.z) - f.core.auditUnseen
        if d.reason != .stale, !d.landing { o.trusted += 1; if s != .neutral { o.steer += 1 } ; if s != .neutral, err > o.unpaid { (o.unpaid, o.unpaidAt) = (err, sinceHover ?? -1) } }
        if f.core.auditLeap, !leapt { o.leaps += 1 }; leapt = f.core.auditLeap } }
    if let l = landing, t >= l + c.start { follows = true }
    let dt = 0.01
    hist.append((t, p, v)); if hist.count > 100 { hist.removeFirst() }
    let air = lift == nil ? V.zero : c.wind(t - lift!, sinceHover, landing.map { t - $0 })
    lag += (V(s.right, s.up, -s.forward) - lag) * (dt/0.075)
    var goal = lift == nil ? V.zero : air
    if lift != nil { if follows { goal.y = -c.sink } else if hover == nil { goal.y = min(0.6, 3*(1.2 - p.y)) } else { goal += V(lag.x*full.right, lag.y*full.up, lag.z*full.forward) } }
    v += (goal - v) * (dt/0.16); p += v*dt; n += 1; t = Double(n)*dt
    if hover == nil, p.y > 1.17 { hover = t; o.hover = t - lift!; o.top = p }
    let m = max(abs(p.x), abs(p.z)); o.far = max(o.far, m); o.farthest = max(o.farthest, hypot(p.x, p.z))
    if o.contact < 0, m + half >= c.w { o.contact = t; o.phase = follows || landing != nil ? "landing" : hover == nil ? "climb" : "flight"; o.after = t - (landing ?? hover ?? 0); if landing == nil { break } }
    if follows, p.y <= 0 { o.down = true; break } }
  o.land = landing.map { $0 - (hover ?? 0) } ?? -1; o.p = p; o.room = c.w - half
  return o }
private let started: [Bool: Double] = { var o = [Bool: Double](); for w in [false, true] {
  o[w] = stride(from: 0.5, through: 5, by: 0.01).first { var c = Cfg(); c.w = $0; c.world = w; c.seconds = -2.2; return sortie(c).lifted } }; return o }()
private func cm(_ a: Double) -> Double { (a*1000).rounded()/10 }
private func r2(_ a: Double) -> Double { (a*100).rounded()/100 }


private struct Row { var n = 0, hit = 0, over = 0.0, text = [String](), lands = [Double](), unpaid = 0.0, leaps = 0, least = 99.0
  mutating func add(_ o: Out, _ seed: Int) { n += 1; lands.append(r2(o.land)); unpaid = max(unpaid, o.unpaid); leaps += o.leaps; least = min(least, o.room - o.far)
    if o.contact >= 0 { hit += 1; over = max(over, o.far - o.room); text.append("s\(seed) \(o.phase) +\(r2(o.after))") } }
  var line: String { "contacts \(hit) of \(n) | past the wall cm \(cm(over)) | least gap cm \(cm(least)) | not charged cm \(cm(unpaid)) | leaps \(leaps) | LAND \(lands) | \(text.joined(separator: ", "))" } }
/// Rows that still end at the wall, with their exact count.
private let known: [String: Int] = [
  // The air starts to move during a step of 30 cm/s, 1.1 m from the wall. It
  // takes 1.5 to 2 s to prove that, and no LAND fits the rest any more.
  "XG as assumed wind 0.06 refused never | to the wall at 0.3 |": 2,
  "XG as assumed wind 0.09 refused never | to the wall at 0.3 |": 6,
  "XG as assumed wind 0.12 refused never | to the wall at 0.3 |": 6,
  "XG as assumed wind 0.12 refused 0.5 s each 3 s | to the wall at 0.3 |": 4,
  // The guard's own doubt at the first place: 7 or 8 mm more than the 10 cm of
  // the row are steered uncharged. No contact.
  "XC climb draught 0.05 camera off -0.2 blind false |": 5,
  "XC climb draught 0.05 camera off -0.2 blind true |": 5,
  "XC climb draught 0.05 camera off -0.15 blind false |": 5,
  "XC climb draught 0.05 camera off -0.15 blind true |": 5,
  // A camera that slides half a metre, slower than the controller's count can
  // tell, with proofs that slide along or come late. Older than this round.
  "XE slide 3 cm/s to 0.49 | proofs none | wind 0.03 leg 0.15 |": 1,
  "XE slide 8 cm/s to 0.49 | proofs none | wind 0.03 leg 0.15 |": 2,
  "XE slide 8 cm/s to 0.49 | proofs none | wind 0.03 leg 0.2 |": 1,
  "XE slide 6 cm leap each 2 s cm/s to 0.49 | proofs none | wind 0.03 leg 0.15 |": 1,
  "XE slide 3 cm/s to 0.49 | proofs in step | wind 0.0 leg 0.15 |": 8,
  "XE slide 3 cm/s to 0.49 | proofs in step | wind 0.0 leg 0.2 |": 8,
  "XE slide 3 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.15 |": 8,
  "XE slide 3 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.2 |": 7,
  "XE slide 3 cm/s to 0.49 | proofs in step | wind 0.06 leg 0.15 |": 6,
  "XE slide 3 cm/s to 0.49 | proofs in step | wind 0.06 leg 0.2 |": 5,
  "XE slide 5 cm/s to 0.49 | proofs in step | wind 0.0 leg 0.15 |": 3,
  "XE slide 5 cm/s to 0.49 | proofs in step | wind 0.0 leg 0.2 |": 3,
  "XE slide 5 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.15 |": 5,
  "XE slide 5 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.2 |": 4,
  "XE slide 5 cm/s to 0.49 | proofs in step | wind 0.06 leg 0.15 |": 1,
  "XE slide 5 cm/s to 0.49 | proofs in step | wind 0.06 leg 0.2 |": 1,
  "XE slide 6 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.15 |": 2,
  "XE slide 6 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.2 |": 2,
  "XE slide 7 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.15 |": 2,
  "XE slide 7 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.2 |": 1,
  "XE slide 8 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.15 |": 3,
  "XE slide 8 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.2 |": 2,
  "XE slide 9 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.15 |": 6,
  "XE slide 9 cm/s to 0.49 | proofs in step | wind 0.03 leg 0.2 |": 6,
  "XE slide 12 cm/s to 0.49 | proofs in step | wind 0.06 leg 0.15 |": 1,
  "XE slide 12 cm/s to 0.49 | proofs in step | wind 0.06 leg 0.2 |": 1,
  "XE slide 6 cm leap each 2 s cm/s to 0.49 | proofs in step | wind 0.0 leg 0.15 |": 4,
  "XE slide 6 cm leap each 2 s cm/s to 0.49 | proofs in step | wind 0.0 leg 0.2 |": 4,
  "XE slide 6 cm leap each 2 s cm/s to 0.49 | proofs in step | wind 0.03 leg 0.15 |": 7,
  "XE slide 6 cm leap each 2 s cm/s to 0.49 | proofs in step | wind 0.03 leg 0.2 |": 6,
  "XE slide 6 cm leap each 2 s cm/s to 0.49 | proofs in step | wind 0.06 leg 0.15 |": 3,
  "XE slide 6 cm leap each 2 s cm/s to 0.49 | proofs in step | wind 0.06 leg 0.2 |": 3,
  "XE slide 3 cm/s to 0.49 | proofs true | wind 0.06 leg 0.15 |": 3,
  "XE slide 3 cm/s to 0.49 | proofs true | wind 0.06 leg 0.2 |": 3,
  "XE slide 5 cm/s to 0.49 | proofs true | wind 0.06 leg 0.15 |": 1,
  "XE slide 5 cm/s to 0.49 | proofs true | wind 0.06 leg 0.2 |": 1,
  "XE slide 9 cm/s to 0.49 | proofs true | wind 0.06 leg 0.15 |": 1,
  "XE slide 9 cm/s to 0.49 | proofs true | wind 0.06 leg 0.2 |": 1,
]
private func check(_ name: [String], _ q: Row, _ more: String = "", wrong: Int = 0) {
  let name = name.joined(separator: " "), count = known[name] ?? 0
  print(name, more, String(q.line.prefix(700)))
  guard fresh == 0 else { return }
  #expect(q.hit + wrong == count, "\(name) \(more) \(q.line)")
  if count > 0 { withKnownIssue("\(count) at the wall: \(name)") { #expect(q.hit + wrong == 0) } }
}
@Test(.enabled(if: attacks)) func tenA_room() {
  for explore in [false, true] { for slow in [true, false] { for s in [0.0, 0.03, 0.06, 0.09, 0.12] { for v in explore ? [0.1, 0.2, 0.3] : [0.0] {
    var q = Row()
    for world in [false, true] { for a in [0.0, 45, 90, 180, 225] { for seed in 0...7 {
      var c = Cfg(); c.world = world; c.w = started[world]!; c.seed = UInt64(seed); c.hidden = seed % 2 == 0 ? 0 : 0.055; c.seconds = 120
      if !slow { c.start = 0.3; c.sink = 0.42 }
      let u = V(cos(a*Double.pi/180), 0, sin(a*Double.pi/180)); c.wind = { _, _, _ in u*s }
      if explore { c.wish = { t, _ in .init(phase: .explore, velocity: Int(t/5) % 2 == 0 ? u*v : u * -v) } }
      q.add(sortie(c), seed) } } }
    q.lands = [q.lands.filter { $0 >= 0 }.min() ?? -1, q.lands.max() ?? -1]
    check(["XA", explore ? "explores at \(v)" : "hovers", slow ? "| landing as assumed (1.5 s, 25 cm/s)" : "| quick landing (0.3 s, 42 cm/s)", "| wind \(s) |"], q) } } } } }
@Test(.enabled(if: attacks)) func tenC_first() {
  for s in [0.0, 0.03, 0.05, 0.08, 0.12] { for err in [-0.4, -0.35, -0.3, -0.25, -0.2, -0.15, 0.0, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4] { for blind in [false, true] {
    var q = Row(), flew = 0, who = [Int]()
    for seed in 0...15 { var c = Cfg(); c.seed = UInt64(seed); c.world = seed % 2 == 1; c.blind = blind; c.w = 1.5; c.wide = 4; c.seconds = 60; c.wind = { _, h, _ in h == nil ? [s,0,0] : .zero }
      c.camera = { h, p in h != nil || p.y > 0.6 ? [err,0,0] : .zero }
      c.wish = { t, _ in .init(phase: .explore, velocity: t < 3 ? .zero : [err < 0 ? 0.2 : -0.2, 0, 0]) }
      let o = sortie(c); q.add(o, seed); if o.steer > 20 { flew += 1; if o.unpaid > 0.1 { who.append(seed) } } }
    check(["XC climb draught \(s) camera off \(err) blind \(blind) |"], q, "flew on \(flew) | charged too little in \(who) |", wrong: who.count) } } } }
@Test(.enabled(if: attacks)) func tenD_leap() {
  for (proof, twin) in [(false, false), (true, true)] { for gone in [0.0, 0.2, 0.3, 0.45, 1.2] { for leg in [0.0, 0.25] { for gap in [0.0, 0.1, 0.15, 0.3, 0.45] { for s in [0.0, 0.03, 0.06] {
    var q = Row()
    for seed in 0...11 { var c = Cfg(); c.world = seed % 2 == 1; c.seed = UInt64(seed); c.w = 1.5; c.wide = 4; c.seconds = 90; c.hasProofs = proof; c.twin = twin
      let at = 12.0 + Double(seed)*0.15
      c.lost = { $0 > at && $0 <= at + gone }; c.camera = { h, _ in (h ?? 0) > at + gone/2 ? [-gap,0,0] : .zero }
      c.wind = { _, h, _ in (h ?? 0) > 5 ? [s,0,0] : .zero }
      c.wish = { t, _ in t < 4 ? .init(phase: .hover) : t < 20 ? .init(phase: .explore, velocity: [0,0,Int((t + 1)/2.5) % 2 == 0 ? leg : -leg]) : .init(phase: .explore, velocity: Int(t/20) % 3 == 0 ? [-0.1,0,0] : [0.15,0,0]) }
      q.add(sortie(c), seed) }
    check(["XD leap \(gap) in a gap of \(gone) leg \(leg) proofs \(proof) wind \(s) |"], q) } } } } } }
@Test(.enabled(if: attacks)) func tenE_slide() {
  for (proof, twin) in [(false, false), (true, true), (true, false)] { for (name, pace, on, every) in [("none", 0.0, 1.0, 1.0), ("3", 0.03, 1.0, 1.0), ("5", 0.05, 1, 1), ("6", 0.06, 1, 1), ("7", 0.07, 1, 1), ("8", 0.08, 1, 1), ("9", 0.09, 1, 1), ("10", 0.1, 1, 1), ("12", 0.12, 1, 1), ("16", 0.16, 1, 1), ("12 half the time", 0.12, 0.5, 1), ("60 for .1 in 1", 0.6, 0.1, 1), ("6 cm leap each 2 s", 1.2, 0.05, 2), ("8 cm leap each 2 s", 1.6, 0.05, 2), ("10 cm leap each 2 s", 2, 0.05, 2), ("10 cm leap each 3 s", 2, 0.05, 3), ("12 cm leap each 3 s", 2.4, 0.05, 3), ("15 cm leap each 5 s", 3, 0.05, 5)] as [(String, Double, Double, Double)] { for gap in [0.3, 0.49] { for wind in [0.0, 0.03, 0.06] { for v in [0.15, 0.2] {
    var q = Row()
    for seed in 0...11 { var c = Cfg(); c.world = seed % 2 == 1; c.seed = UInt64(seed); c.w = 1.5; c.wide = 4; c.seconds = 120; c.hasProofs = proof; c.twin = twin
      c.camera = { h, _ in let t = max(0, (h ?? 0) - 10), k = (t/every).rounded(.down); return [-min(gap, pace*(k*on + min(on, t - k*every))),0,0] }
      c.wind = { _, h, _ in (h ?? 0) > 5 ? [wind,0,0] : .zero }
      c.wish = { t, _ in t < 30 ? .init(phase: .hover) : .init(phase: .explore, velocity: Int(t/20) % 3 == 0 ? [-0.1,0,0] : [v,0,0]) }
      q.add(sortie(c), seed) }
    check(["XE slide \(name) cm/s to \(gap) | proofs \(proof ? twin ? "in step" : "true" : "none") | wind \(wind) leg \(v) |"], q) } } } } } }
@Test(.enabled(if: attacks)) func tenG_steps() {
  for slow in [true, false] { for s in [0.0, 0.02, 0.03, 0.04, 0.06, 0.09, 0.12] { for (name, on, every) in [("never", 0.0, 9.0), ("0.5 s each 3 s", 0.5, 3)] { for way in ["to the wall", "to and fro", "across"] { for speed in [0.1, 0.15, 0.2, 0.3] {
    var q = Row()
    for w in [1.8, 2.5] { for seed in 0...5 { var c = Cfg(); c.world = seed % 2 == 1; c.seed = UInt64(seed); c.w = w; c.wide = 4; c.seconds = 90
      if !slow { c.start = 0.3; c.sink = 0.42 }
      c.wind = { _, h, _ in (h ?? 0) > 4 ? [s,0,0] : .zero }
      c.refuse = { t in t > 3 && t.truncatingRemainder(dividingBy: every) < on }
      c.wish = { t, _ in t < 2 ? .init(phase: .hover) : .init(phase: .explore, velocity: way == "across" ? [0,0,Int(t/4) % 2 == 0 ? speed : -speed] : way == "to and fro" ? [Int(t/4) % 2 == 0 ? speed : -speed,0,0] : [speed,0,0]) }
      q.add(sortie(c), seed) } }
    check(["XG", slow ? "as assumed" : "quick landing", "wind \(s) refused \(name) | \(way) at \(speed) |"], q) } } } } } }

/// One clean leap during legs: which are missed, at what size and moment?
@Test(.enabled(if: attacks)) func tenL_legs() {
  for leg in [0.1, 0.15, 0.2, 0.25, 0.3] { for gap in [0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45] { for (proof, s) in [(false, 0.0), (true, 0.0), (true, 0.03)] {
    var q = Row(), missed = 0
    for seed in 0...39 { var c = Cfg(); c.world = seed % 2 == 1; c.seed = UInt64(seed % 8); c.w = 1.5; c.wide = 4; c.seconds = 70; c.hasProofs = proof; c.twin = proof
      let at = 12.0 + Double(seed)*0.0625
      c.camera = { h, _ in (h ?? 0) > at ? [-gap,0,0] : .zero }; c.wind = { _, h, _ in (h ?? 0) > 5 ? [s,0,0] : .zero }
      c.wish = { t, _ in t < 4 ? .init(phase: .hover) : t < 20 ? .init(phase: .explore, velocity: [0,0,Int((t + 1)/2.5) % 2 == 0 ? leg : -leg]) : .init(phase: .explore, velocity: Int(t/20) % 3 == 0 ? [-0.1,0,0] : [0.15,0,0]) }
      let o = sortie(c); q.add(o, seed); if o.unpaid > gap - 0.02, o.leaps == 0 { missed += 1 } }
    check(["XL leap \(gap) on legs of \(leg), proofs in step \(proof), wind \(s) |"], q, "never seen nor charged \(missed) of 40 |", wrong: missed) } } } }
/// What the check costs honest flights: the share of wished steps refused.
@Test(.enabled(if: attacks)) func tenM_cost() {
  for s in [0.0, 0.03, 0.06] { for w in [1.5, 2.0, 2.5, 4.0] { for way in ["to and fro", "across", "upwind"] { for speed in [0.1, 0.2, 0.3] {
    var wished = 0, refused = 0, lands = 0, early = 99.0
    for seed in 0...7 { var c = Cfg(); c.world = seed % 2 == 1; c.seed = UInt64(seed); c.w = w; c.wide = 4; c.seconds = 60
      c.wind = { _, h, _ in (h ?? 0) > 4 ? [s,0,0] : .zero }
      c.wish = { t, _ in let v = Int(t/3) % 2 == 0 ? speed : -speed
        return t < 6 ? .init(phase: .hover) : .init(phase: .explore, velocity: way == "across" ? [0,0,v] : way == "upwind" ? [t < 9 ? -speed : v,0,0] : [v,0,0]) }
      let o = sortie(c); wished += o.wished; refused += o.refused; if o.land >= 0 { lands += 1; early = min(early, o.land) } }
    print("XM wind \(s) wall \(w) | \(way) at \(speed) | refused %", r2(100*Double(refused)/Double(max(1, wished))), "| LAND in a minute \(lands) of 8, first", early) } } } } }
/// The way down is checked in flight as well, not only once it stands still.
@Test func stepsKeepRoomForTheLanding() {
  for s in [0.06, 0.09, 0.12] { for speed in [0.1, 0.2] { for seed in 0...3 {
    var c = Cfg(); c.world = seed % 2 == 1; c.seed = UInt64(seed); c.w = 2.5; c.wide = 4; c.seconds = 60
    c.wind = { _, h, _ in (h ?? 0) > 4 ? [s,0,0] : .zero }
    c.wish = { t, _ in t < 2 ? .init(phase: .hover) : .init(phase: .explore, velocity: [speed,0,0]) }
    let o = sortie(c)
    #expect(o.contact < 0, "wind \(s) step \(speed) seed \(seed): \(o.phase) +\(o.after)")
  } } }
  // Faster, and closer, with a pause now and then.
  for seed in 0...5 {
    var c = Cfg(); c.world = seed % 2 == 1; c.seed = UInt64(seed); c.w = 1.8; c.wide = 4; c.seconds = 60
    c.wind = { _, h, _ in (h ?? 0) > 4 ? [0.09,0,0] : .zero }
    c.refuse = { t in t > 3 && t.truncatingRemainder(dividingBy: 3) < 0.5 }
    c.wish = { t, _ in t < 2 ? .init(phase: .hover) : .init(phase: .explore, velocity: [0.3,0,0]) }
    #expect(sortie(c).contact < 0, "seed \(seed)")
  }
}
/// A step is refused while a stop after it, a second to notice and the whole
/// landing still fit. 20 cm more are the stated margin, the corners of the
/// body and the error of the place.
@Test func stepsCountTheWayTheyStillGo() {
  let speed = 0.3
  for s in [0.03, 0.06] {
    var c = Cfg(); c.w = 2.2; c.wide = 4; c.seconds = 60
    c.wind = { _, h, _ in (h ?? 0) > 2 ? [s,0,0] : .zero }
    c.wish = { t, _ in t < 2 ? .init(phase: .hover) : .init(phase: .explore, velocity: [t < 8 ? -0.2 : speed,0,0]) }
    let o = sortie(c), need = speed*0.35 + speed*speed/1.2 + s*(1 + 1.5 + 1.2/0.25)
    #expect(o.flownTo > 0.3 && o.flownTo + need + 0.2 < o.room && o.contact < 0)
  }
}
/// Steps that win ground against the wind go on, even where nothing fits yet.
@Test func stepsAgainstTheWindGoOn() {
  for s in [0.06, 0.09] { for speed in [0.2, 0.3] {
    var c = Cfg(); c.w = 1.6; c.wide = 4; c.seconds = 16
    c.wind = { _, h, _ in (h ?? 0) > 9 ? [s,0,0] : .zero }
    c.wish = { t, p in .init(phase: .explore, velocity: [t < 8.5 ? (p.x < 0.9 ? 0.2 : 0) : p.x > -0.8 ? -speed : 0,0,0]) }
    let o = sortie(c)
    #expect(o.land < 0 && o.p.x < 0.3)
  } }
}
