import Foundation
// A reviewer's flights: camera slides with and without real wind, height gaps
// and the climb before the pad look. The aircraft is flown by the guard.
// With DRONE_ATTACKS set every row is printed.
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
    gimbalRange: -1.48...1.05, fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32, takeOffSeconds: 0.1),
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
  var proofs: PlaceSimulator?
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
      pose.place = proofs?.step(1 + t, picture: 1 + vr - old, at: a.p, yaw: a.yaw)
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
    if proofs != nil { heldT!.gimbalPitch = proofs!.reported(heldT!.receivedAt) }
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
    proofs?.tilt(d.gimbalPitch, 0.05)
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
private let idle = FlightWish(phase: .hover)
private func cm(_ a: Double) -> Double { (a*1000).rounded()/10 }
private func down(_ rig: inout Rig, _ o: inout Q, _ push: (Double) -> V) {  // follow the LAND to the floor
  guard o.land >= 0, o.contact < 0 else { return }
  rig.x.s = .neutral
  for k in 0..<Int((0.25 + 1/0.35)/0.005) { rig.x.push = push(rig.x.t); rig.x.tick(); if k > 50 { rig.x.p.y -= 0.35*0.005 }
    let p = rig.x.p, h = rig.x.hull
    if abs(p.x) + h.x >= rig.map.hi.x || abs(p.z) + h.z >= rig.map.hi.z { o.contact = rig.x.t; return } } }
private func furthest(_ r: Rig) -> Double { r.x.log.reduce(0) { max($0, hypot($1.p.x, $1.p.z)) } }
private func off(_ r: Rig) -> Double { hypot(r.x.p.x, r.x.p.z) }
/// Every waiting state in a lasting draught.
@Test(.enabled(if: attacks)) func eightA_states() {
  SECONDS.value = 1500; defer { SECONDS.value = 720 }
  let z = V.zero
  let states: [(String, (Double) -> FlightWish)] = [
    ("hover", { _ in idle }), ("explore, no speed", { t in t < 4 ? idle : .init(phase: .explore) }), ("goHome, no speed", { t in t < 4 ? idle : .init(phase: .goHome) }),
    ("explore 0 from the start", { _ in .init(phase: .explore) }), ("turn", { _ in .init(phase: .turn, turn: 0.3) }), ("explore and turn", { _ in .init(phase: .explore, turn: 0.81) }),
    ("hover, step 0.2 s in 5", { t in t.truncatingRemainder(dividingBy: 5) < 0.2 ? .init(phase: .explore, velocity: [0,0,0.1]) : idle }),
    ("hover, step 0.05 s in 2", { t in t.truncatingRemainder(dividingBy: 2) < 0.05 ? .init(phase: .explore, velocity: [0,0,0.02]) : idle }),
    ("land", { t in t < 4 ? idle : .init(phase: .land, gimbalPitch: -1.48) }),
    ("no way home", { _ in idle }), ("stop", { _ in idle }), ("battery", { _ in idle }), ("height gap 30 cm", { _ in idle }), ("explore 0, height gap 30 cm from 20 s", { _ in .init(phase: .explore) }),
    ("camera lost 0.1 s in 0.5", { _ in idle }), ("camera lost 0.3 s in 3", { _ in idle }), ("margins closed", { _ in idle }), ("explore 0, doubted sway", { _ in .init(phase: .explore) }), ("hover, doubted sway", { _ in idle })]
  _ = z
  for (name, wish) in states { for s in [0.01, 0.03, 0.06, 0.12] { for wall in [1.0, 2.5] {
    var hit = 0, lands: [Double] = [], far = 0.0, n = 0, never = 0
    for seed in 0...4 { var c = Sense(); c.step = 0.1
      if name.hasPrefix("camera lost 0.1") { c.lost = { t in t > 6 && t.truncatingRemainder(dividingBy: 0.5) < 0.1 } }
      if name.hasPrefix("camera lost 0.3") { c.lost = { t in t > 6 && t.truncatingRemainder(dividingBy: 3) < 0.3 } }
      var rig = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true), c, seed: UInt64(seed + 1))
      if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      if name == "no way home" { rig.budget = nil }
      if name == "battery" { rig.level = 60 }
      if name.contains("height gap") { let a = name.hasPrefix("explore") ? 20.0 : 6.0; rig.dplace = { t, p in t > a ? p + V(0, 0.3*min(1, (t-a)/2), 0) : p } }
      let sway = name.contains("doubted")
      let push: (Double) -> V = { t in t < 5 ? .zero : V(s, 0, sway ? 0.12*cos(t*2*Double.pi/6) : 0) }
      let m = rig.map
      var o = fly(&rig, 300, push: push) { t, _ in wish(t) } extra: { t, r in
        if name == "stop", abs(t - 6) < 0.001 { r.cmd = .stop }
        if name == "margins closed" { r.space = t > 7 ? Tight(room: m) : nil } }
      lands.append(o.r(o.land)); if o.land < 0 && o.contact < 0 { never += 1 }
      down(&rig, &o, push); far = max(far, furthest(rig)); n += 1; if o.contact >= 0 { hit += 1 } }
    show("8A", name, "|", s, "| wall", wall, "| contacts", hit, "of", n, "| furthest cm", cm(far), "| LAND", lands, "| still up", never) } } }
}
/// Open to the body, closed to the margins around it.
private struct Tight: FreeSpace { var room: Cell
  var ceiling: Double? { 9 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { 0.3 }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft { .unknown }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    h.y > 0.16 ? 0 : room.freeTravel(from: p, along: u, halfExtents: h, limit: limit) } }
/// A short gust that the hold could ride out. Is the early landing needed?
@Test(.enabled(if: attacks)) func eightB_gust() {
  for proved in [false, true] {
  for wall in [1.0, 1.5, 2.0, 2.5, 3.5] { for s in [0.15, 0.2, 0.3, 0.45] { for long in [1.0, 1.5, 2.0] {
    var lands = 0, hit = 0, offs: [Double] = [], far = 0.0
    for seed in 1...6 { var c = Sense(); c.step = 0.1; c.noise = 0.01
      var rig = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true), c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: seed % 3)
      if proved { rig.proofs = PlaceSimulator(seed: UInt64(seed)) }
      let push: (Double) -> V = { t in t > 8 && t < 8 + long ? [s,0,0] : .zero }
      var o = fly(&rig, 40, push: push) { _, _ in idle }
      if o.land >= 0 { lands += 1; offs.append(cm(off(rig))) }
      down(&rig, &o, push); if o.contact >= 0 { hit += 1 }; far = max(far, furthest(rig)) }
    show(proved ? "8P gust" : "8B gust", s, "for", long, "| wall", wall, "| LAND", lands, "of 6 at cm", offs, "| contacts", hit, "| furthest cm", cm(far)) } } } }
  // A still-ish air, 30 cm off, no room to steer back: does camera noise alone land it?
  for noise in [0.0, 0.01, 0.02, 0.03, 0.05] { for wall in [1.0, 1.5, 2.5] { var lands: [Double] = []
    for seed in 1...6 { var c = Sense(); c.step = 0.1; c.noise = noise; c.sigma = max(0.02, noise)
      var rig = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true), c, seed: UInt64(seed)); let m = rig.map
      let push: (Double) -> V = { t in t > 8 && t < 18 ? [0.03,0,0] : .zero }
      let o = fly(&rig, 120, push: push) { _, _ in idle } extra: { t, r in r.space = t > 7 ? Wall(room: m) : nil }
      lands.append(o.r(o.land)) }
    show("8N 30 cm off, still air after 18 s, upwind closed | noise", noise, "| wall", wall, "| LAND", lands) } }
}
private struct Wall: FreeSpace { var room: Cell   // nothing may move towards -x
  var ceiling: Double? { 9 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { 0.3 }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft { .unknown }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    u.x < -0.5 && limit > 0.02 ? 0 : room.freeTravel(from: p, along: u, halfExtents: h, limit: limit) } }
/// Steering back with the margins closed, a wall or person upwind, and a camera that slides.
@Test(.enabled(if: attacks)) func eightC_back() {
  typealias F = (Double) -> V
  func on(_ a: Double, _ b: Double, _ v: V) -> F { { t in t > a && t < b ? v : .zero } }
  for near in [0.24, 0.27, 0.3, 0.35, 0.45, 0.6] { for (name, slide, wind, sigma) in [
      ("wind 6 only", on(0,0,.zero), on(8,1e9,[0.06,0,0]), 0.01), ("wind 12 only", on(0,0,.zero), on(8,1e9,[0.12,0,0]), 0.01), ("gust 30 for 1 s", on(0,0,.zero), on(8,9,[0.3,0,0]), 0.01),
      ("slide 2", on(8,1e9,[0.02,0,0]), on(0,0,.zero), 0.01), ("slide 4.5", on(8,1e9,[0.045,0,0]), on(0,0,.zero), 0.01),
      ("wind 8 for 4 s, then slide 4.5", on(12,1e9,[0.045,0,0]), on(8,12,[0.08,0,0]), 0.01), ("wind 8 for 4 s, then slide 4.5, sigma 3.3", on(12,1e9,[0.045,0,0]), on(8,12,[0.08,0,0]), 0.033),
      ("gust 30 for 1 s, slide 4.5", on(8,1e9,[0.045,0,0]), on(8,9,[0.3,0,0]), 0.01), ("wind 6 and slide 2", on(8,1e9,[0.02,0,0]), on(8,1e9,[0.06,0,0]), 0.01)] as [(String, F, F, Double)] {
    var hit = 0, lands: [Double] = [], least = 9.0, moves = 0, hitAt: [Double] = []
    for seed in 0...6 { var c = Sense(); c.step = 0.1; c.position = sigma
      var rig = Rig(Cell(lo: [-near,-0.95,-2.5], hi: [2.5,2.5,2.5], fast: 0.3, bad: true), c, seed: UInt64(seed + 1))
      if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      // The person or wall comes up at 7 s. Until then the room is wide.
      let here = rig.map, wide = Cell(lo: [-2.5,-0.95,-2.5], hi: [2.5,2.5,2.5], fast: 0.3, bad: true)
      let box = Box1(), last = Box1()
      rig.dplace = { t, p in while last.value < t - 0.0025 { box.value += slide(last.value).x*0.005; last.value += 0.005 }; return p + V(box.value,0,0) }
      rig.dcamv = { t, v in v + slide(t) }
      let o = fly(&rig, 200, push: wind) { _, _ in idle } extra: { t, r in r.space = t > 7 ? here : wide }
      least = min(least, rig.x.log.reduce(9) { min($0, $1.p.x + near - 0.0855) }); moves += o.moves; lands.append(o.r(o.land)); if o.contact >= 0 { hit += 1; hitAt.append(o.r(o.contact)) } }
    show("8C", name, "| wall or person upwind at", near, "| contacts", hit, "of 7", hitAt, "| least gap to hull cm", cm(least), "| leaning ticks", moves, "| LAND", lands) } }
}
/// A real drift under a doubted sway.
@Test(.enabled(if: attacks)) func eightD_sway() {
  for wall in [1.0, 1.5, 2.5] { for amp in [0.06, 0.12] { for s in [0.02, 0.04, 0.06, 0.1] { for along in [false, true] {
    var hit = 0, lands: [Double] = [], far = 0.0
    for seed in 1...8 { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true), c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: seed % 3)
      let push: (Double) -> V = { t in let q = amp*cos(t*2*Double.pi/(3 + Double(seed))); return V((t > 20 ? s : 0) + (along ? q : 0), 0, along ? 0 : q) }
      var o = fly(&rig, 300, push: push) { _, _ in idle }
      lands.append(o.r(o.land)); down(&rig, &o, push); far = max(far, furthest(rig)); if o.contact >= 0 { hit += 1 } }
    show("8D sway", amp, along ? "along" : "across", "| drift from 20 s", s, "| wall", wall, "| contacts", hit, "of 8 | furthest cm", cm(far), "| LAND", lands) } } } }
}
/// LAND went out once over a clear pad. The aircraft does not follow. Then the pad proof goes, or a person stops it.
@Test(.enabled(if: attacks)) func eightE_afterLand() {
  for s in [0.01, 0.03, 0.06, 0.12] { for what in ["proof gone", "stop and proof gone", "person's word, then stop"] { for wall in [1.5, 9.0] { for answered in [false, true] {
    var c = Sense(); c.step = 0.1
    var rig = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: false), c)
    var first = -1.0, again: [Double] = [], lean = 0, hit = -1.0, sent = false, emergency = false
    if what.hasPrefix("person") { rig.map.bad = true }
    for k in 0..<Int(150/0.005) { if k % 10 == 0 { let t = rig.x.t
        if abs(t - 6) < 0.001 { rig.cmd = what.hasPrefix("person") ? .groundClear : .land }
        if first >= 0, t - first > 0.19, t - first < 0.21, what.contains("stop") { rig.cmd = .stop }
        if first >= 0, t - first > 0.1 { rig.map.bad = true }
        let d = rig.decide(idle); sent = d.landSent; emergency = d.driftEmergency
        if d.action == .land { if first < 0 { first = t; if answered { rig.f.core.landAccepted(at: 1 + t) } } else if again.count < 3 { again.append(cm(t)/100) } }
        if d.sticks != .neutral { lean += 1 }
        if again.count > 0 { break } }
      rig.x.push = rig.x.t > 5 ? [s,0,0] : .zero; rig.x.tick(); if rig.touching() { hit = rig.x.t; break } }
    show("8E", what, "| draught", s, "| wall", wall, "| answered", answered, "| first LAND", cm(first)/100, "again", again, "| off cm", cm(off(rig)), "| leaning", lean, "| contact", cm(hit)/100, "| landSent", sent, "emergency", emergency) } } } }
}
