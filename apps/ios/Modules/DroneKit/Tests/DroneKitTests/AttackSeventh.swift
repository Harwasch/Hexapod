import Foundation
// A reviewer's flights: camera slides with and without real wind, height gaps
// and the climb before the pad look. The aircraft is flown by the guard.
// With DRONE_ATTACKS set every row is printed.
import Testing
@testable import DroneKit
private typealias V = SIMD3<Double>
private func note(_ parts: Any...) { if attacks { print(parts.map { "\($0)" }.joined(separator: " ")) } }
private let HULL = V(0.14,0.06,0.14)
private struct Rng { var s: UInt64
  mutating func n() -> Double { s = s &* 6364136223846793005 &+ 1442695040888963407; return Double((s ^ (s >> 29)) >> 11) * 0x1p-53 }
  mutating func pm() -> Double { 2*n() - 1 }
  mutating func g() -> Double { (0..<12).reduce(-6.0) { a, _ in a + n() } } }
/// Axis-aligned known-empty room. Outside is solid or unknown.
private struct Cell: FreeSpace {
  var lo = V(repeating: -9.5), hi = V(repeating: 9.5)
  var fast = 0.5, bad = false
  var ceiling: Double? { 9 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { fast }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft { bad ? .unknown : .clear(surfaceHeight: -1, seenAt: SEEN.value) }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    let q = p + u*limit
    for i in 0..<3 where min(p[i], q[i]) - h[i] <= lo[i] || max(p[i], q[i]) + h[i] >= hi[i] { return 0 }
    return limit
  }
}
private func len(_ v: V) -> Double { (v*v).sum().squareRoot() }
private func rot(_ q: SIMD4<Double>, _ v: V) -> V { let a = V(q.x,q.y,q.z)
  func x(_ a: V, _ b: V) -> V { V(a.y*b.z - a.z*b.y, a.z*b.x - a.x*b.z, a.x*b.y - a.y*b.x) }
  let k = x(a, v)*2.0; return v + k*q.w + x(a, k) }
private final class Box1: @unchecked Sendable { var value = 0.0 }
private var LENS: Lens { WIDE.value > 0 ? Lens(fx: 0.55, fy: 0.55*16/9, cx: 0.5, cy: 0.5, calibrated: true) : Lens(fx: 0.4, fy: 0.4, cx: 0.5, cy: 0.5, calibrated: true) }
private func down(_ p: V) -> Pose { let c = 0.5.squareRoot(); return Pose(position: p, rotation: [-c,0,0,c]) }
private let REAL = Box1(), FIRST = Box1(), LIFT = Box1(), SIGMA0 = Box1(), WIDE = Box1()
private let SECONDS: Box1 = { let b = Box1(); b.value = 720; return b }()
private let SEEN = Box1()
private func prof(_ hull: V = HULL) -> DroneProfile {
  var p = DroneProfile(model: "Simulated", simulated: REAL.value == 0, halfExtents: hull, lens: LENS,
    gimbalRange: -1.48...1.05, fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32),
    flightSeconds: SECONDS.value, speedCap: 3, wind: REAL.value == 0 ? 0.45 : 0)
  if REAL.value != 0 { p.proven = FlightGuardCore.requiredProof }
  return p
}
private struct Snap { var t = -9.0; var p = V.zero, v = V.zero; var yaw = 0.0 }
private struct Plant {
  var n = 0, t = 0.0, p = V.zero, v = V.zero, yaw = 0.0, w = 0.0, lag = SIMD4<Double>.zero
  var push = V.zero            // disturbance speed added after the controller
  var grip = 1e9
  var pivot = 0.0              // metres from tracked centre to the true yaw axis
  var s = Sticks.neutral, sentAt = -9.0
  var log = [Snap()]
  mutating func tick() {
    let dt = 0.005; n += 1; t = Double(n)*dt
    let i = t - sentAt <= 0.15 ? s : .neutral
    lag += (SIMD4(i.right, i.up, i.forward, i.turn) - lag) * (dt/0.075)
    w += (lag.w - w) * (dt/0.12); yaw += w*dt
    let x = 3*lag.x, z = 3*lag.z
    var dv = (V(x*cos(yaw)+z*sin(yaw), 0.8*lag.y, x*sin(yaw)-z*cos(yaw)) - v) * (dt/0.16)
    if len(dv) > grip*dt { dv = dv * (grip*dt/len(dv)) }
    v += dv
    let total = v + push + V(cos(yaw),0,sin(yaw)) * (w*pivot)
    p += total*dt
    log.append(Snap(t: t, p: p, v: total, yaw: yaw))
  }
  func at(_ x: Double) -> Snap { let i = Int((x/0.005).rounded(.down)); return i < 1 ? log[0] : log[min(i, log.count-1)] }
  var hull: V { let c = abs(cos(yaw)), s = abs(sin(yaw)); return [0.0855*c+0.0835*s, 0.027, 0.0855*s+0.0835*c] }
}
private struct Sense {
  var sigma = 0.02, position = 0.01     // reported one sigma
  var step = 0.0                        // controller speed resolution
  var noise = 0.0, scale = 1.0, turnBias = 0.0
  var bias = V.zero, wobble = 0.0
  var cameraStuck = false, fcStuck = false, placeStuck = false
  var yawDrift = 0.0                    // controller yaw drift rad/s
  var lost: (Double) -> Bool = { _ in false }
}
private struct Rig {
  var f: Fixture, x = Plant(), c = Sense(), map: Cell, r = Rng(s: 5)
  var hidden = 0.085, old = 0.0, radioLag = 0.04, sendLag = 0.0, conf = 1.0, cam = 1.0, open = false, name = "", pend: [(Double, Sticks)] = [], short = 0, slack = 9.0, top = 0.0, vshort = 0, vslack = 9.0, wider = 0, worstGap = 0.0, markMode = 0, frozenAt = 1e9, markN = 0, net = 0.0, help = -1.0
  var heldPose: PoseEstimate?, heldT: Telemetry?, lastV = -1.0, lastB = -1.0
  var battery = 90.0, pitch: Double? = nil, level = 90.0, cmd = FlightGuardCore.OperatorCommand.none, budget: Double? = 1, producer = false, stale = 0.0, appLost = 1e9, radioLost = 1e9,  frozenBattery = false, demanded = false, space: (any FreeSpace)?, see = true, honest: Honest?, every = 0.06, dh: (Double) -> Double = { _ in 0 }, dyaw: (Double) -> Double = { _ in 0 }, dfcv: (Double, V) -> V = { $1 }, dcamv: (Double, V) -> V = { $1 }, dplace: (Double, V) -> V = { $1 }
  init(_ map: Cell, _ c: Sense, draft: Mission = testDraft(), hull: V = HULL, seed: UInt64 = 5) {
    self.map = map; self.c = c; r = Rng(s: seed)
    f = Fixture(core: testCore(prof(hull), draft: draft, padPicture: .notConnected))
    if SIGMA0.value > 0 { f.pose.error = SIGMA0.value }
    f.prime(); f.pose.error = 0.01
  }
  func turned(_ v: V, _ a: Double) -> V { [v.x*cos(a)-v.z*sin(a), v.y, v.x*sin(a)+v.z*cos(a)] }
  mutating func decide(_ wish: FlightWish) -> FlightGuardCore.Decision {
    let t = x.t
    let vr = min(t, (t/every + 1e-9).rounded(.down)*every), br = min(t, (t/0.05 + 1e-9).rounded(.down)*0.05)
    if vr != lastV && vr < radioLost {
      lastV = vr; let a = x.at(vr - hidden - old)
      let place = c.placeStuck ? V.zero : dplace(t, a.p)
      let wob = V(sin(vr*1.7), 0, cos(vr*2.2)) * c.wobble
      let yaw = a.yaw + dyaw(t) + (c.wobble > 0 ? 0.008*sin(vr) : 0)
      var pose = PoseEstimate(time: 1 + vr - old, state: c.lost(t) ? .lost : .locked,
        body: Pose(position: place + wob, rotation: [0, sin(-yaw/2), 0, cos(yaw/2)]), error: c.position, confidence: conf)
      let v = c.cameraStuck ? V.zero : turned(a.v*c.scale + c.bias, c.turnBias)
      pose.velocity = dcamv(t, v) + V(r.g(), 0, r.g())*c.noise
      pose.velocityError = c.sigma
      pose.camera = down(place + wob)
      heldPose = pose
    }
    if br != lastB && br < radioLost {
      lastB = br; let b = x.at(br - radioLag)
      let v = turned((c.fcStuck ? V.zero : turned(b.v*c.scale + c.bias, c.turnBias)) + V(r.g(), 0, r.g())*c.noise, -b.yaw)
      func q(_ a: Double) -> Double { c.step == 0 ? a : (a/c.step).rounded()*c.step }
      if !frozenBattery { battery = level - t*100/SECONDS.value }
      let fcv: V = turned(dfcv(t, turned([q(v.x), q(v.y), q(v.z)], b.yaw)), -b.yaw)
      heldT = Telemetry(receivedAt: 1 + br, flight: .flying, motorsOn: true, batteryPercent: battery, height: 1 + b.p.y + dh(t),
        velocity: fcv, attitude: [0, b.yaw + c.yawDrift*br, 0], landingDemanded: demanded)
      heldT!.gimbalPitch = pitch
      if honest != nil { honest!.put(br, x.at(br), battery); if let h = honest!.get(t) { heldT = h } }
    }
    SEEN.value = 1 + t - stale
    let frozen = t > frozenAt
    if !frozen || markMode > 0 { markN += 1 }
    // 0 none, 1 same mark, 2 two pictures in turn, 3 codec noise, 4 mark missing every other time
    let n = UInt64(1000 + markN)
    let mark: UInt64? = !frozen ? (markMode == 0 ? nil : n) : markMode == 0 ? nil : markMode == 1 ? 7 : markMode == 2 ? 7 + UInt64((t*20).rounded())%2 : markMode == 3 ? n : (UInt64((t*20).rounded())%2 == 0 ? nil : 7)
    _ = mark
    let d = f.core.step(now: 1 + t, wish: wish, pose: heldPose!, telemetry: heldT!, pictureAt: heldPose!.time,
      space: space ?? map, appAt: 1 + min(t, appLost), command: cmd, returnSeconds: budget, pictureMark: mark)
    cmd = .none
    if d.sticks != .neutral && FIRST.value < 0 { FIRST.value = t }
    audit(t, d); net += d.sticks.right*3*0.05; if d.needsHelp && help < 0 { help = t }
    pend.append((t + sendLag, open ? Sticks(right: wish.velocity.x/3, up: 0, forward: -wish.velocity.z/3, turn: wish.turn) : d.sticks))
    while let p = pend.first, p.0 <= t + 1e-9 { x.s = p.1; x.sentAt = t; pend.removeFirst() }
    return d
  }
  // My own sum of every term the joined rule charged, at the speed actually commanded.
  mutating func audit(_ t: Double, _ d: FlightGuardCore.Decision) {
    let g = V(d.sticks.right*3, d.sticks.up*0.8, -d.sticks.forward*3), v = len(g)
    guard v > 0, let p = heldPose, let b = p.body, let m = p.velocity, let f = heldT, let w = f.velocity else { return }
    top = max(top, v)
    let w2 = rot(b.rotation, w), u = rot(b.rotation, g)/v, age = 1 + t - min(p.time, f.receivedAt), R = 0.35 + age
    func stop(_ q: Double) -> Double { R*q + q*q/2.4 }
    func cross(_ q: V) -> Double { let k = (q*u).sum(); return max(0, (q*q).sum() - k*k).squareRoot() }
    let T = R + max(v, len(m), len(w2))/1.2
    let half = 0.14*2.0.squareRoot() + 0.08 + 3*max(0.01, p.error) + 3*max(0.01, p.velocityError)*(age + T) + 0.45*(age + T)
      + max(stop(cross(m)), stop(cross(w2))) + stop(v)*hypot(u.x, u.z)*sin(0.15 + 0.1*R)
    let a = b.position, e = a + u*stop(v)
    for i in [0, 2] { let s = min(map.hi[i] - max(a[i], e[i]), min(a[i], e[i]) - map.lo[i]) - half
      slack = min(slack, s); if s < -1e-6 { short += 1 } }
    let gap = abs(b.position.y - (f.height! - 1 + LIFT.value)); worstGap = max(worstGap, gap)
    if gap > 0.1 + min(0.1, 2*p.error) + 1e-9 { wider += 1 }
    let tall = 0.06 + 0.08 + 3*max(0.01, p.error) + 3*max(0.01, p.velocityError)*(age + T) + 0.45*(age + T) + max(stop(cross(m)), stop(cross(w2))) + gap
    let v1 = min(map.hi.y - max(a.y, e.y), min(a.y, e.y) - map.lo.y) - tall
    vslack = min(vslack, v1); if v1 < -1e-6 { vshort += 1 } }
  func touching() -> Bool {
    let p = x.p, h = x.hull
    for i in 0..<3 where p[i] - h[i] <= map.lo[i] || p[i] + h[i] >= map.hi[i] { return true }
    return false
  }
}


/// Port of codex/feat-drone-f Readings.swift, realistic mode, sampled at 20 Hz.
private struct Honest {
  var r: Rng, scale, phase, yb, yw, gauge: Double, queue: [(Double, Double, Telemetry)] = [], last: Telemetry?, lastSample = -1.0
  init(seed: UInt64, scene: Int) { r = Rng(s: seed*7919 + 13); for _ in 0..<5 { _ = r.n() }
    scale = 1 + r.pm()*(scene == 0 ? 0.05 : 0.09); phase = r.pm()*Double.pi; yb = 2*r.pm(); yw = scene == 2 ? 1.5 : 4; gauge = r.pm()*1.5 }
  mutating func put(_ t: Double, _ s: Snap, _ battery: Double) {
    let drop = r.pm() < -0.97, late = r.pm() < -0.96
    let latency = 0.040 + 0.015*r.pm() + (late ? 0.22 + 0.10*r.pm() : 0)
    let deg = Double.pi/180, m = s.yaw + deg*(yb + yw*sin(phase + t/37) + 0.12*r.pm())
    var v = s.v*scale
    for i in 0..<3 { v[i] += 0.025*sin(phase + t/23 + Double(i)*2) + 0.015*r.pm(); v[i] = (v[i]*10).rounded()/10 }
    let my = (m/deg*10).rounded()/10*deg
    let h = ((1 + s.p.y + 0.07*sin(phase + t/32) + 0.02*r.pm())*10).rounded()/10
    let c = cos(my), q = sin(my)
    let level = (battery + gauge + 0.35*r.pm()).rounded()
    if drop { return }
    queue.append((t + latency, t, Telemetry(receivedAt: 1 + t + latency, flight: .flying, motorsOn: true, batteryPercent: level, height: h,
      velocity: [v.x*c + v.z*q, v.y, -v.x*q + v.z*c], attitude: [0, my, 0])))
    queue.sort { $0.0 < $1.0 }
  }
  mutating func get(_ t: Double) -> Telemetry? {
    while let f = queue.first, f.0 <= t { queue.removeFirst(); if f.1 > lastSample { lastSample = f.1; last = f.2 } }
    return last } }
private struct Q: CustomStringConvertible { var stale = -1.0, land = -1.0, contact = -1.0, staleTicks = 0, runs = 0, moves = 0, after = 0, closest = 9.0
  func r(_ a: Double) -> Double { (a*100).rounded()/100 }
  var description: String { "first stale \(r(stale)) LAND \(r(land)) contact \(r(contact)) stale ticks \(staleTicks) in \(runs) spells, moving ticks \(moves)" } }
private func fly(_ rig: inout Rig, _ seconds: Double, from: Double = 0, push: (Double) -> V = { _ in .zero }, _ wish: (Double, Rig) -> FlightWish, extra: (Double, inout Rig) -> Void = { _, _ in }, after: (FlightGuardCore.Decision) -> Void = { _ in }) -> Q {
  var o = Q(), was = false
  for k in 0..<Int(seconds/0.005) {
    if k % 10 == 0 { let w = wish(rig.x.t, rig); extra(rig.x.t, &rig); let d = rig.decide(w), t = rig.x.t; after(d)
      let now = d.reason == .stale
      if now && t >= from { if o.stale < 0 { o.stale = t - from }; o.staleTicks += 1; if !was { o.runs += 1 } }; was = now
      if d.sticks != .neutral && t >= from { o.moves += 1 }
      if d.action == .land { o.land = t - from; break } }
    rig.x.push = push(rig.x.t); rig.x.tick()
    if rig.touching() { o.contact = rig.x.t - from; break } }
  return o }
private let idle = FlightWish(phase: .hover)
private func cm(_ a: Double) -> Double { (a*1000).rounded()/10 }
private func down(_ rig: inout Rig, _ o: inout Q, _ push: (Double) -> V) {  // follow the LAND to the floor
  guard o.land >= 0, o.contact < 0 else { return }
  rig.x.s = .neutral
  for k in 0..<Int((0.25 + 1/0.35)/0.005) { rig.x.push = push(rig.x.t); rig.x.tick(); if k > 50 { rig.x.p.y -= 0.35*0.005 }
    let p = rig.x.p, h = rig.x.hull
    if abs(p.x) + h.x >= rig.map.hi.x || abs(p.z) + h.z >= rig.map.hi.z { o.contact = rig.x.t; return } } }
/// The aircraft is steered by the guard. Camera slide and true wind are written separately as speeds over time.
@Test func sevenA_blind() {
  SECONDS.value = 1500; defer { SECONDS.value = 720 }
  typealias F = (Double) -> V
  func on(_ a: Double, _ b: Double, _ v: V) -> F { { t in t > a && t < b ? v : .zero } }
  func sum(_ a: @escaping F, _ b: @escaping F) -> F { { a($0) + b($0) } }
  let none: F = { _ in .zero }
  for s in [0.02, 0.03, 0.045] { let far = 0.4/s, big = 1e9
    let cases: [(String, F, F, (Double) -> FlightWish)] = [   // name, slide, wind, wish
      ("plain slide", on(5,big,[s,0,0]), none, { _ in idle }),
      ("40 cm, 20 s pause, on again", sum(on(5,5+far,[s,0,0]), on(25+far,big,[s,0,0])), none, { _ in idle }),
      ("40 cm +x, 40 cm +z, 40 cm +x", { t in let u = t - 5; return u < 0 || u > 3*far ? .zero : u < far || u > 2*far ? V(s,0,0) : V(0,0,s) }, none, { _ in idle }),
      ("circle of 30 cm radius", { t in t > 5 ? V(cos((t-5)*s/0.3),0,sin((t-5)*s/0.3))*s : .zero }, none, { _ in idle }),
      ("circle of 60 cm radius", { t in t > 5 ? V(cos((t-5)*s/0.6),0,sin((t-5)*s/0.6))*s : .zero }, none, { _ in idle }),
      ("wind 8 cm/s for 6 s, then slide same way", on(13,big,[s,0,0]), on(5,11,[0.08,0,0]), { _ in idle }),
      ("wind 8 cm/s for 3 s, then slide same way", on(10,big,[s,0,0]), on(5,8,[0.08,0,0]), { _ in idle }),
      ("wind 12 cm/s for 2 s, then slide same way", on(10,big,[s,0,0]), on(5,7,[0.12,0,0]), { _ in idle }),
      ("wind 8 cm/s for 6 s, then slide opposite", on(13,big,[-s,0,0]), on(5,11,[0.08,0,0]), { _ in idle }),
      ("wind 40 cm of steering, then slide opposite", on(7+far,big,[-s,0,0]), on(5,5+far,[s,0,0]), { _ in idle }),
      ("slide with lasting wind 6 cm/s same way", on(5,big,[s,0,0]), on(5,big,[0.06,0,0]), { _ in idle }),
      ("slide with lasting wind 3 cm/s across", on(5,big,[s,0,0]), on(5,big,[0,0,0.03]), { _ in idle }),
      ("slide, explorer leaves hover 0.2 s in 5", on(5,big,[s,0,0]), none, { t in t.truncatingRemainder(dividingBy: 5) < 0.2 ? FlightWish(phase: .explore, velocity: [0,0,0.1]) : idle }),
      ("slide, explorer turns 0.5 s in 5", on(5,big,[s,0,0]), none, { t in t.truncatingRemainder(dividingBy: 5) < 0.5 ? FlightWish(phase: .turn, turn: 0.3) : idle }),
      ("slide while touring 2 m legs", on(5,big,[s,0,0]), none, { t in let k = t.truncatingRemainder(dividingBy: 24); return k < 10 ? FlightWish(phase: .explore, velocity: [0,0,0.1]) : k < 12 ? idle : k < 22 ? FlightWish(phase: .explore, velocity: [0,0,-0.1]) : idle })]
    for wall in [1.5, 2.5] { for real in [false, true] { for (name, slide, wind, wish) in cases {
      var hit = 0, lands: [Double] = [], went = 0.0, steer = 0.0, asked: [Double] = []
      for seed in 1...(real ? 6 : 1) {
        var c = Sense(); c.step = 0.1
        var rig = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true), c, seed: UInt64(seed))
        if real { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
        let box = Box1(), bz = Box1(), lastT = Box1()
        rig.dplace = { t, p in while lastT.value < t - 0.0025 { let v = slide(lastT.value); box.value += v.x*0.005; bz.value += v.z*0.005; lastT.value += 0.005 }
          return p + V(box.value,0,bz.value) }
        rig.dcamv = { t, v in v + slide(t) }
        var o = fly(&rig, 400, push: wind) { t, _ in wish(t) }
        for q in rig.x.log { went = max(went, hypot(q.p.x, q.p.z)) }
        steer = max(steer, abs(rig.net)); asked.append(o.r(rig.help)); lands.append(o.r(o.land))
        down(&rig, &o, wind); if o.contact >= 0 { hit += 1 } }
      note("7A", name, "|", s, "| wall", wall, real ? "honest" : "rounded", "| contacts", hit, "of", real ? 6 : 1, "| really moved cm", cm(went), "| net x steering cm", cm(steer), "| asks", asked, "| LAND", lands)
      // Known: the controller reads a whole count for 6 cm/s of wind, so 2 cm/s
      // of slide inside it look like more wind. The base hits a wall in all these rows.
      let hidden = name.contains("lasting wind 6") && s < 0.03 && wall > 2 && !real
      if hidden { withKnownIssue { #expect(hit == 0) } }
      else { #expect(hit == 0 && (went < 1.2 || name.contains("lasting wind 6")), "\(name) \(s) wall \(wall) \(real ? "honest" : "rounded"): \(hit) contacts, moved \(cm(went)) cm") } } } } }
}
/// Height veto. Camera height wrong by e, controller height wrong by b, errors stated right or wrong.
@Test func sevenB_height() {
  for (s0, s1) in [(0.01,0.01), (0.05,0.01), (0.01,0.033), (0.033,0.033), (0.05,0.05), (0.07,0.07)] {
    SIGMA0.value = s0
    for e in [-0.35, -0.24, -0.18, -0.12, 0.12, 0.18, 0.24, 0.35] { for b in [-0.09, 0.0, 0.09] {
      var hit = 0, runs = 0, moves = 0, wider = 0, vshort = 0, vs = 9.0, gap = 0.0, near = 9.0, lands = 0
      for fast in [false, true] { for room in 0..<8 { for kind in 0..<3 {
        var c = Sense(); c.position = s1
        // Up: ceiling or shelf from just above the smallest box. Down: table.
        let h = 0.6 + 0.12*Double(room)
        var rig = Rig(Cell(lo: [-4, kind == 1 ? -h : -1.6, -4], hi: [4, kind == 1 ? 3 : h, 4], fast: 0.5, bad: true), c, seed: UInt64(room+1))
        rig.dplace = { t, p in p + V(0, fast ? (t > 4 ? e : 0) : e*max(0, min(1, (t-3)/3)), 0) }; rig.dh = { t in b*max(0, min(1, (t-3)/3)) }
        let o = fly(&rig, 25) { t, _ in if t < 7 { return idle }
          let k = t.truncatingRemainder(dividingBy: 6)
          return kind == 2 ? FlightWish(phase: .explore, velocity: [k < 3 ? 0.2 : -0.2,0,0]) : FlightWish(phase: .explore, velocity: [0, kind == 1 ? -0.15 : 0.15, 0]) }
        runs += 1; if o.contact >= 0 { hit += 1 }; if o.land >= 0 { lands += 1 }; moves += o.moves; wider += rig.wider; vshort += rig.vshort; vs = min(vs, rig.vslack); gap = max(gap, rig.worstGap)
        for q in rig.x.log { near = min(near, min(rig.map.hi.y - q.p.y, q.p.y - rig.map.lo.y) - 0.027) } } } }
      note("7B sigma at launch", s0, "now", s1, "| camera", cm(e), "controller", cm(b), "| contacts", hit, "of", runs, "| LAND", lands, "| moves", moves, "| beyond base limit", wider, "| largest gap moved on cm", cm(gap), "| vertical under-charged", vshort, "slack cm", cm(vs), "| closest cm", cm(near))
      #expect(hit == 0 && vshort == 0, "camera \(e) controller \(b) sigma \(s1)") } } }
  // How long does a steady gap inside the wider limit really let it fly?
  for (s0, s1) in [(0.02,0.033), (0.033,0.033), (0.01,0.01)] { SIGMA0.value = s0; for g in [0.11, 0.13, 0.145, 0.16, 0.18, 0.199, 0.22] { for real in [false, true] {
    var m = 0, lands: [Double] = [], lost = 0, last = 0.0
    for seed in 1...4 { var c = Sense(); c.position = s1; var rig = Rig(Cell(lo: [-9,-3,-9], hi: [9,4,9], fast: 0.5, bad: true), c, seed: UInt64(seed)); rig.c.sigma = 0.08
      if real { rig.honest = Honest(seed: UInt64(seed), scene: 0) }
      rig.dplace = { t, p in p + V(0, g*max(0, min(1, (t-3)/2)), 0) }
      let o = fly(&rig, 60, from: 5) { t, _ in let k = t.truncatingRemainder(dividingBy: 8); return t < 5 ? idle : FlightWish(phase: .explore, velocity: [k < 4 ? 0.2 : -0.2,0,0]) } extra: { t, r in if r.x.s != .neutral { last = t } }
      m += o.moves; lands.append(o.r(o.land)); lost += o.staleTicks }
    note("7S steady height gap cm", cm(g), "sigma", s0, s1, real ? "honest" : "exact", "| moving ticks", m, "of about 4400 | position-lost ticks", lost, "| LAND", lands, "| last movement s", cm(last)/100)
    if g < 0.2 && (s1 > 0.01 || !real) { #expect(lands.allSatisfy { $0 < 0 }, "gap \(g) sigma \(s1) \(real): LAND \(lands)") }
    if g < (s1 > 0.02 ? 0.165 : 0.115) { #expect(m > 3000, "gap \(g) sigma \(s1) \(real): \(m) moving ticks") } } } }
  SIGMA0.value = 0
}

/// The climb before the pad look.
@Test func sevenC_climb() {
  WIDE.value = 1; defer { WIDE.value = 0 }
  let land = FlightWish(phase: .land, gimbalPitch: -1.48), home = FlightWish(phase: .goHome, gimbalPitch: -1.48)
  let wishes: [(String, (Double) -> FlightWish)] = [("land", { t in t < 4 ? idle : land }),
    ("land and hover by turns, 2 s", { t in t < 4 || Int(t/2) % 2 == 0 ? idle : land }), ("land and hover by turns, 0.1 s", { t in t < 4 || Int(t/0.1) % 2 == 0 ? idle : land }),
    ("land, home, explore", { t in t < 4 ? idle : [land, home, FlightWish(phase: .explore, velocity: [0,0,0.1]), idle][Int(t/3) % 4] })]
  for y in [1.3, 1.6, 1.9] { for (name, w) in wishes { for (fault, e, b, sink) in [("none",0.0,0.0,0.0), ("controller 20 cm low",0.0,-0.2,0.0), ("controller drifts down 5 mm/s",0.0,-9.0,0.0), ("camera 11 cm low",-0.11,0.0,0.0), ("sinks 3 cm/s",0.0,0.0,-0.03)] {
    var hit = 0, why = "", high = 0.0, low = 9.0, climbs = 0, up = 0, n = 0, lands = 0
    for top in [1.9, 2.1, 2.3, 2.5, 2.8, 4.0] where top > y + 0.1 { var c = Sense(); c.position = fault.hasPrefix("controller 20") ? 0.033 : 0.01
      var rig = Rig(Cell(lo: [-3,-3,-3], hi: [3,top - 1,3], fast: 0.5, bad: true), c); rig.pitch = -1.48
      if c.position > 0.02 { rig.f = { var f = Fixture(core: testCore(prof(), padPicture: .notConnected)); f.pose.error = 0.033; f.prime(); return f }() }
      rig.dplace = { _, p in p + V(0,e,0) }; rig.dh = { t in b == -9 ? -0.005*t : b }
      var rising = false, rose = -9.0, clock = 0.0
      let o = fly(&rig, 90, push: { t in [0, t > 4 ? sink : t > 0.5 && t < 3.5 ? (y - 1)/3 : 0, 0] }) { t, _ in w(t) } after: { d in if d.sticks == .neutral { why = "\(d.reason)" }; if d.sticks.up > 0 { up += 1; if !rising { climbs += 1 }; rising = true; rose = clock } else if clock - rose > 1 { rising = false }; clock += 0.05 }
      n += 1; if o.contact >= 0 { hit += 1 }; if o.land >= 0 { lands += 1 }
      for q in rig.x.log { high = max(high, 1 + q.p.y); low = min(low, top - 1 - q.p.y - 0.027) } }
    note("7C from", y, "|", name, "|", fault, "| contacts", hit, "of", n, "| highest true m", cm(high)/100, "| least gap to ceiling cm", cm(low), "| climb ticks", up, "in", climbs, "climbs | LAND", lands)
    #expect(hit == 0 && climbs <= 2*n && up <= 120*n, "\(y) \(name) \(fault): \(hit) contacts, \(climbs) climbs") } } }
  // A person orders a landing, or the camera or radio is lost, in the middle of the climb.
  for what in ["land", "stop", "land here", "camera lost", "radio lost", "app silent", "height gap"] { var rig = Rig(Cell(lo: [-3,-3,-3], hi: [3,3,3], fast: 0.5, bad: true), Sense()); rig.pitch = -1.48
    var before = 0, after = 0, late = 0.0, when = 99.0, said = "", act = -1.0, peak = 0.0
    rig.c.lost = { t in what == "camera lost" && t > 5 }; if what == "radio lost" { rig.radioLost = 5 }; if what == "app silent" { rig.appLost = 5 }; if what == "height gap" { rig.dh = { $0 > 5 ? 0.3 : 0 } }
    for k in 0..<Int(20/0.005) { if k % 10 == 0 { let t = rig.x.t
        if abs(t - 5) < 0.001 { rig.cmd = what == "land" ? .land : what == "stop" ? .stop : what == "land here" ? .landHere : .none }
        let d = rig.decide(t < 4 ? idle : land)
        if d.sticks.up > 0 { if t < 5 - 0.001 { before += 1 } else { after += 1; late = t - 5 } }
        if d.action == .land && act < 0 { act = t - 5 }; if t > 5.5 && said == "" { said = "\(d.reason)" } }
      rig.x.push = [0, rig.x.t > 0.5 && rig.x.t < 3.5 ? 0.1 : 0, 0]; rig.x.tick(); peak = max(peak, rig.x.p.y) }
    when = late; note("7P", what, "at 5 s | climb ticks before", before, "after", after, "last", cm(when)/100, "s later | first LAND", cm(act)/100, "| reason then", said, "| peak m", cm(1 + peak)/100) }
}
/// Frozen pictures behind a tracker that keeps giving new times.
@Test func sevenD_marks() {
  for mode in 0...4 { for wall in [1.0, 2.5] { for speed in [0.03, 0.05, 0.07, 0.12] { for real in [false, true] {
    var hit = 0, lands: [Double] = [], lost: [Double] = []
    for seed in 1...(real ? 6 : 1) { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true), c, seed: UInt64(seed))
      if real { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      rig.markMode = mode; rig.frozenAt = 5; let at = Box1(); rig.dplace = { t, p in if t <= 5 { at.value = p.x; return p }; return V(at.value, p.y, p.z) }; rig.dcamv = { t, v in t > 5 ? .zero : v }
      let push: (Double) -> V = { t in [t > 5 ? speed*min(1, (t-5)/0.5) : 0,0,0] }
      var o = fly(&rig, 300, from: 5, push: push) { _, _ in idle }
      lands.append(o.r(o.land)); lost.append(o.r(o.stale)); down(&rig, &o, push); if o.contact >= 0 { hit += 1 } }
    note("7D", ["no mark", "same mark", "two pictures in turn", "codec noise (new mark)", "mark missing every other tick"][mode], "| wall", wall, "| drift", speed, real ? "honest" : "rounded", "| contacts", hit, "of", lands.count, "| position lost", lost, "| LAND", lands) } } } }
}

