// The reviewer's attacks on the rounded witness. Prints numbers, see Experiments/CLOUD.md.
import Foundation
import Testing
@testable import DroneKit
private typealias V = SIMD3<Double>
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
private final class Box1: @unchecked Sendable { var value = 0.0 }
private var LENS: Lens { Lens(fx: 0.4, fy: 0.4, cx: 0.5, cy: 0.5, calibrated: true) }
private func down(_ p: V) -> Pose { let c = 0.5.squareRoot(); return Pose(position: p, rotation: [-c,0,0,c]) }
private let SECONDS: Box1 = { let b = Box1(); b.value = 720; return b }()
private let SEEN = Box1()
private func prof(_ hull: V = HULL) -> DroneProfile {
  DroneProfile(model: "Simulated", simulated: true, halfExtents: hull, lens: LENS,
    gimbalRange: -1.48...1.05, fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32, takeOffSeconds: 0.1),
    flightSeconds: SECONDS.value, speedCap: 3, wind: 0.45)
}
private struct Snap { var t = -9.0; var p = V.zero, v = V.zero; var yaw = 0.0 }
private struct Plant {
  var n = 0, t = 0.0, p = V.zero, v = V.zero, yaw = 0.0, w = 0.0, lag = SIMD4<Double>.zero
  var push = V.zero            // disturbance speed added after the controller
  var pivot = 0.0              // metres from tracked centre to the true yaw axis
  var s = Sticks.neutral, sentAt = -9.0
  var log = [Snap()]
  mutating func tick() {
    let dt = 0.005; n += 1; t = Double(n)*dt
    let i = t - sentAt <= 0.15 ? s : .neutral
    lag += (SIMD4(i.right, i.up, i.forward, i.turn) - lag) * (dt/0.075)
    w += (lag.w - w) * (dt/0.12); yaw += w*dt
    let x = 3*lag.x, z = 3*lag.z
    v += (V(x*cos(yaw)+z*sin(yaw), 0.8*lag.y, x*sin(yaw)-z*cos(yaw)) - v) * (dt/0.16)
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
  var heldPose: PoseEstimate?, heldT: Telemetry?, lastV = -1.0, lastB = -1.0
  var battery = 90.0, pitch: Double? = nil, level = 90.0, cmd = FlightGuardCore.OperatorCommand.none, budget: Double? = 1, producer = false, stale = 0.0, appLost = 1e9, radioLost = 1e9,  frozenBattery = false, demanded = false, space: (any FreeSpace)?, see = true, honest: Honest?, every = 0.06, dh: (Double) -> Double = { _ in 0 }, dyaw: (Double) -> Double = { _ in 0 }, dfcv: (Double, V) -> V = { $1 }, dcamv: (Double, V) -> V = { $1 }, dplace: (Double, V) -> V = { $1 }
  init(_ map: Cell, _ c: Sense, draft: Mission = testDraft(), hull: V = HULL, seed: UInt64 = 5) {
    self.map = map; self.c = c; r = Rng(s: seed)
    f = Fixture(core: testCore(prof(hull), draft: draft, padPicture: .notConnected)); f.prime()
  }
  func turned(_ v: V, _ a: Double) -> V { [v.x*cos(a)-v.z*sin(a), v.y, v.x*sin(a)+v.z*cos(a)] }
  mutating func decide(_ wish: FlightWish) -> FlightGuardCore.Decision {
    let t = x.t
    let vr = min(t, (t/every + 1e-9).rounded(.down)*every), br = min(t, (t/0.05 + 1e-9).rounded(.down)*0.05)
    if vr != lastV && vr < radioLost {
      lastV = vr; let a = x.at(vr - 0.085)
      let place = c.placeStuck ? V.zero : dplace(t, a.p)
      let wob = V(sin(vr*1.7), 0, cos(vr*2.2)) * c.wobble
      let yaw = a.yaw + dyaw(t) + (c.wobble > 0 ? 0.008*sin(vr) : 0)
      var pose = PoseEstimate(time: 1 + vr, state: c.lost(t) ? .lost : .locked,
        body: Pose(position: place + wob, rotation: [0, sin(-yaw/2), 0, cos(yaw/2)]), error: c.position, confidence: 1)
      let v = c.cameraStuck ? V.zero : turned(a.v*c.scale + c.bias, c.turnBias)
      pose.velocity = dcamv(t, v) + V(r.g(), 0, r.g())*c.noise
      pose.velocityError = c.sigma
      pose.camera = down(place + wob)
      heldPose = pose
    }
    if br != lastB && br < radioLost {
      lastB = br; let b = x.at(br - 0.04)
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
    let d = f.core.step(now: 1 + t, wish: wish, pose: heldPose!, telemetry: heldT!, pictureAt: heldPose!.time,
      space: space ?? map, appAt: 1 + min(t, appLost), command: cmd, returnSeconds: budget )
    cmd = .none
    x.s = d.sticks; x.sentAt = t
    return d
  }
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
private struct Q: CustomStringConvertible, Flown { var stale = -1.0, land = -1.0, contact = -1.0, staleTicks = 0, runs = 0, moves = 0, after = 0, closest = 9.0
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
private let wide = Cell(lo: [-9,-0.95,-9], hi: [9,4,9], fast: 0.3, bad: true)
private let idle = FlightWish(phase: .hover)
private func tour(_ t: Double) -> FlightWish { let i = Int(t/4) % 8
  switch i { case 0: return FlightWish(phase: .explore, velocity: [0,0,-0.2]); case 2: return FlightWish(phase: .explore, velocity: [0.2,0,0]); case 4: return FlightWish(phase: .explore, velocity: [0,0,0.2]); case 6: return FlightWish(phase: .explore, velocity: [-0.2,0,0])
  case 1, 5: return FlightWish(phase: .turn, turn: 0.4); default: return idle } }
private func far(_ a: V, _ b: V) -> Double { let d = a - b; return (d*d).sum().squareRoot() }

private let REQ = [false]
private func MODE(_ r: inout Rig, _ b: Bool) {}


private let hall = Cell(lo: [-4,-0.95,-4], hi: [4,4,4], fast: 0.3, bad: true)
private let leg = FlightWish(phase: .explore, velocity: [0.2,0,0]), back = FlightWish(phase: .explore, velocity: [-0.2,0,0])
/// Honest readings, ordinary hover heights. Nothing is wrong with the aircraft.
@Test(.enabled(if: attacks)) func fourA_heights() {
  SECONDS.value = 2400
  for err in [0.01, 0.02] { for y in [0.0, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08] { for touring in [false, true] {
    var lands = 0, first = 9e9, lost = 0, ticks = 0, moves = 0
    for seed in 1...12 { var c = Sense(); c.noise = 0.003; c.position = err
      var rig = Rig(wide, c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: 0)
      rig.x.p.y = y; rig.x.log = [Snap(p: rig.x.p)]
      let o = fly(&rig, 1200, push: { t in [0.01*sin(t*0.6),0,0.01*cos(t*0.5)] }) { t, _ in touring ? tour(t) : idle }
      if o.land >= 0 { lands += 1; first = min(first, o.land) }; if o.stale >= 0 { lost += 1 }; ticks += o.staleTicks; moves += o.moves }
    show("4A honest 20 min, position error", err, "true height", 1 + y, touring ? "tour " : "hover", "landed", lands, "of 12, first at", lands > 0 ? first.rounded() : -1, "position lost in", lost, "stale ticks", ticks, "moves", moves)
  } } }
  SECONDS.value = 720
}
/// The aircraft hovers still. Camera place and camera speed agree with each other but slide slowly.
@Test(.enabled(if: attacks)) func fourB_cameraSlides() {
  for real in [false, true] { for (d, ang) in [(0.02,0.0),(0.03,0.0),(0.045,0.0),(0.049,0.0),(0.055,0.0),(0.065,45.0),(0.08,0.0)] {
    let a = ang*Double.pi/180, u = V(cos(a),0,sin(a))
    func make(_ until: Double, _ map: Cell) -> Rig { var c = Sense(); c.step = 0.1
      var rig = Rig(map, c, draft: testDraft(rectangle(x: -100...100, z: -100...100))); if real { rig.honest = Honest(seed: 3, scene: 0) }
      rig.dplace = { t, p in p + u*(d*max(0, min(t, until) - 6)) }; rig.dcamv = { t, v in t > 6 && t < until ? v + u*d : v }; return rig }
    var open = wide; open.lo = [-90,-0.95,-90]; open.hi = [90,4,90]
    var rig = make(1e9, open)
    let o = fly(&rig, 480, from: 6) { t, _ in t > 3 && t < 3.8 ? FlightWish(phase: .explore, velocity: u*0.15) : idle }
    let kept = o.stale < 0 ? 474 : o.stale
    var r2 = make(6 + min(60, 3.0/d), hall)   // slides at most 3 m, then the explorer flies back the other way
    let w = fly(&r2, 200, from: 6) { t, r in t > 3 && t < 3.8 ? FlightWish(phase: .explore, velocity: u*0.15) : t < 8 + min(60, 3.0/d) ? idle : FlightWish(phase: .explore, velocity: u*(-0.2)) }
    show("4B camera slides", d, "angle", ang, real ? "honest" : "rounded", "accepted for", o.r(kept), "s =", (kept*d*100).rounded(), "cm wrong; then flies back: LAND", w.r(w.land), "contact", w.r(w.contact), "moves", w.moves)
  } }
}
/// A real push below half a count. The camera is right, the controller reads zero.
@Test(.enabled(if: attacks)) func fourC_push() {
  for real in [false, true] { for d in [0.02, 0.03, 0.045, 0.049, 0.06, 0.08, 0.12] { for nudge in [false, true] {
    var c = Sense(); c.step = 0.1; var rig = Rig(small, c); if real { rig.honest = Honest(seed: 3, scene: 0) }
    let o = fly(&rig, 300, from: 6, push: { t in [t > 6 ? d*min(1,(t-6)/2) : 0,0,0] }) { t, _ in nudge && t > 3 && t < 3.8 ? FlightWish(phase: .explore, velocity: [0.15,0,0]) : idle }
    show("4C push", d, real ? "honest" : "rounded", nudge ? "after a short leg" : "from launch", o, "x", o.r(rig.x.p.x)) } } }
}
private let small = Cell(lo: [-2.5,-0.95,-2.5], hi: [2.5,1.6,2.5], fast: 0.3, bad: true)
@Test(.enabled(if: attacks)) func fourD_bias() {
  for (n, f) in [("+4 cm/s", { (v: V) in v + V(0.04,0,0) }), ("+7 cm/s", { v in v + V(0.07,0,0) }), ("+10 cm/s", { v in v + V(0.1,0,0) }), ("x 0.75", { v in v*0.75 }), ("x 1.25", { v in v*1.25 }), ("x 0.5", { v in v*0.5 })] as [(String, (V) -> V)] {
    for touring in [false, true] { var rig = Rig(wide, Sense()); rig.dfcv = { t, v in let q = t > 6 ? f(v) : v; return V((q.x*10).rounded()/10,(q.y*10).rounded()/10,(q.z*10).rounded()/10) }
      let o = fly(&rig, 480, from: 6) { t, _ in touring ? tour(t) : idle }
      show("4D controller speed", n, touring ? "tour " : "hover", o) }
    // Same fault in the camera speed only, or in camera place and speed together.
    var a = Rig(wide, Sense()); a.dcamv = { t, v in t > 6 ? f(v) : v }
    show("4D camera speed only", n, "tour ", fly(&a, 480, from: 6) { t, _ in tour(t) })
  }
  for k in [0.4, 0.5, 0.6, 0.75, 1.3, 1.6] { for s in [0.1, 0.15, 0.2] { var rig = Rig(wide, Sense()); rig.c.step = 0.1
    rig.dplace = { t, p in V(p.x*k, p.y, p.z*k) }; rig.dcamv = { t, v in V(v.x*k, v.y, v.z*k) }
    let o = fly(&rig, 30, from: 0) { t, _ in t < 1 ? idle : FlightWish(phase: .explore, velocity: [s,0,0]) }
    show("4D camera scale", k, "leg at", s, o, "real x", o.r(rig.x.p.x), "believed", o.r(rig.x.p.x*k)) } }
}
@Test(.enabled(if: attacks)) func fourE_heightGrows() {
  for (n, f) in [("barometer drifts +1 mm/s", { (t: Double) in 0.001*t }), ("barometer drifts -5 mm/s", { t in -0.005*t }), ("steps of 5 cm every 10 s", { t in 0.05*(t/10).rounded(.down) }), ("saw 0 to 13 cm, 20 s", { t in 0.0065*t.truncatingRemainder(dividingBy: 20) }), ("saw 0 to 30 cm, 4 s", { t in 0.075*t.truncatingRemainder(dividingBy: 4) }), ("0.3 for 1.9 s, 0 for .7 s", { t in t.truncatingRemainder(dividingBy: 2.6) < 1.9 ? 0.3 : 0 })] as [(String, (Double) -> Double)] {
    var rig = Rig(wide, Sense()); rig.dh = { t in t > 6 ? f(t - 6) : 0 }; var lastMove = 0.0, worst = 0.0
    let o = fly(&rig, 400, from: 6) { t, _ in tour(t) } extra: { t, r in if r.x.s != .neutral && t > 6 { lastMove = t - 6; worst = max(worst, abs(f(t - 6))) } }
    show("4E", n, o, "last movement at", o.r(lastMove), "largest height error while moving", (worst*100).rounded(), "cm") }
  for climb in [0.05, 0.02] { var rig = Rig(wide, Sense()); rig.dfcv = { t, v in V(v.x, 0, v.z) }; rig.dh = { t in 0 }
    var top = 0.0, frozen = 0.0
    rig.dh = { t in 0 } ; _ = frozen; frozen = 0
    rig.honest = nil
    let o = fly(&rig, 60, from: 6, push: { t in [0, t > 6 ? climb : 0, 0] }) { t, _ in tour(t) } extra: { t, r in let y = r.x.p.y; r.dh = { _ in t > 6 ? -y : 0 }; if r.x.s != .neutral { top = y } }
    show("4E real climb", climb, "m/s with the barometer stuck", o, "height gained at last movement", (top*100).rounded(), "cm") }
}
@Test(.enabled(if: attacks)) func fourF_gaps() {
  for every in [0.42, 0.48, 0.54, 0.6] { for (n, e) in [("none", { (r: inout Rig) in }), ("height 0.13", { r in r.dh = { $0 > 10 ? 0.13 : 0 } }), ("height 0.3", { r in r.dh = { $0 > 10 ? 0.3 : 0 } }), ("yaw 7 deg", { r in r.dyaw = { t in max(0, min(0.122, t-10)) } }), ("yaw 25 deg", { r in r.dyaw = { t in max(0, min(0.436, t-10)) } }), ("camera speed zero", { r in r.dcamv = { _, _ in .zero } }), ("camera speed reversed", { r in r.dcamv = { _, v in V.zero - v } })] as [(String, (inout Rig) -> Void)] {
    let push = n.hasPrefix("camera"); var rig = Rig(push ? small : wide, Sense()); rig.every = every; e(&rig)
    let o = fly(&rig, 60, from: 10, push: { t in [push && t > 2 ? 0.08*min(1,(t-2)/2) : 0,0,0] }) { t, _ in push ? idle : tour(t) }
    show("4F fixes every", every, n, o, "x", o.r(rig.x.p.x)) } }
}
@Test(.enabled(if: attacks)) func fourG_recovery() {
  for (n, on, off) in [("one fault of 3 s", 3.0, 1e9), ("1.9 s on, .7 off", 1.9, 0.7), ("1.0 on, .6 off", 1.0, 0.6), ("1.9 on, 1.2 off", 1.9, 1.2)] {
    func bad(_ t: Double) -> Bool { t > 10 && (t - 10).truncatingRemainder(dividingBy: on + off) < on }
    for (what, e) in [("height 0.5", { (r: inout Rig) in r.dh = { bad($0) ? 0.5 : 0 } }), ("fc speed +0.3", { r in r.dfcv = { t, v in bad(t) ? v + V(0.3,0,0) : v } }), ("camera speed +0.3", { r in r.dcamv = { t, v in bad(t) ? v + V(0.3,0,0) : v } })] as [(String, (inout Rig) -> Void)] {
      var rig = Rig(wide, Sense()); e(&rig); var again = -1.0, during = 0
      let o = fly(&rig, 70, from: 10) { t, _ in tour(t) } extra: { t, r in if r.x.s != .neutral { if bad(t) { during += 1 } else if t > 10 && again < 0 { again = t - 10 } } }
      show("4G", n, what, o, "moving ticks during the fault", during, "first movement after it", o.r(again)) } }
}

private func highLaunch(_ rig: inout Rig) {   // the same start as Fixture.prime, but the barometer reads 0.1 m on the ground
  rig.f = Fixture(core: testCore(prof(), padPicture: .notConnected)); let flying = rig.f.telemetry
  rig.f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0.1, velocity: .zero, attitude: .zero)
  rig.f.pose.body?.position.y = -1
  _ = rig.f.step(0); _ = rig.f.step(0.25); let up = rig.f.step(0.3, .takeOff).action == .takeOff
  if !up { show("5 launch refused") }
  rig.f.offset = 1; rig.f.pose.body?.position.y = 0; rig.f.telemetry = flying
}
/// Honest barometer whose slow 7 cm wave was already at its real value at launch.
@Test(.enabled(if: attacks)) func fiveA_launch() {
  SECONDS.value = 2400
  for err in [0.01, 0.025, 0.05] { for touring in [false, true] { var lands = [Int](repeating: 0, count: 2), n = [0, 0], first = 9e9, moves = 0, lost = 0
    for seed in 1...24 { var c = Sense(); c.noise = 0.003; c.position = err
      var rig = Rig(wide, c, seed: UInt64(seed)); let h = Honest(seed: UInt64(seed), scene: 0); rig.honest = h
      let ground = (0.07*sin(h.phase)*10).rounded()/10, k = ground > 0.05 ? 1 : 0   // a reading of -0.1 is treated as 0 here
      if k == 1 { highLaunch(&rig) }
      let o = fly(&rig, 1200, push: { t in [0.01*sin(t*0.6),0,0.01*cos(t*0.5)] }) { t, _ in touring ? tour(t) : idle }
      n[k] += 1; if o.land >= 0 { lands[k] += 1; first = min(first, o.land) }; if o.stale >= 0 { lost += 1 }; moves += o.moves }
    show("5A honest 20 min, position error", err, touring ? "tour " : "hover", "launch read 0: landed", lands[0], "of", n[0], "| launch read 0.1: landed", lands[1], "of", n[1], "first at", first < 9e8 ? first.rounded() : -1, "position lost in", lost, "moves", moves) } }
  SECONDS.value = 720
}
/// The camera slides for a while as the aircraft hovers, then the explorer flies on. Does the guard forget the miss?
@Test(.enabled(if: attacks)) func fiveB_forget() {
  let hall = Cell(lo: [-4,-0.95,-4], hi: [4,4,4], fast: 0.3, bad: true)
  for real in [false, true] { for d in [0.03, 0.045] { for miss in [0.3, 0.6, 1.0, 1.5, 2.0, 2.5] { for dir in [-1.0, 1.0] {
    var c = Sense(); c.step = 0.1; var rig = Rig(hall, c); if real { rig.honest = Honest(seed: 3, scene: 0) }
    let end = 6 + miss/d
    rig.dplace = { t, p in p + V(d*max(0, min(t, end) - 6),0,0) }; rig.dcamv = { t, v in t > 6 && t < end ? v + V(d,0,0) : v }
    let o = fly(&rig, 200, from: 6) { t, _ in t > 3 && t < 3.8 ? FlightWish(phase: .explore, velocity: [0.15,0,0]) : t < end + 2 ? idle : FlightWish(phase: .explore, velocity: [0.2*dir,0,0]) }
    show("5B camera slid", d, "m/s for", (miss*100).rounded(), "cm,", real ? "honest" : "rounded", dir < 0 ? "flies back" : "flies on", ": first stale", o.r(o.stale), "LAND", o.r(o.land), "contact", o.r(o.contact), "moves", o.moves, "real x", o.r(rig.x.p.x)) } } } }
}
/// A steady height error that the old guard only blocked on.
@Test(.enabled(if: attacks)) func fiveC_height() {
  for e in [0.12, 0.13, 0.15, 0.19, 0.21] { for hovering in [true, false] { var rig = Rig(wide, Sense()); rig.dh = { t in t > 10 ? e : 0 }
    let o = fly(&rig, 60, from: 10) { t, _ in hovering ? idle : tour(t) }
    show("5C steady height error", e, hovering ? "hover" : "tour", o) } }
}
