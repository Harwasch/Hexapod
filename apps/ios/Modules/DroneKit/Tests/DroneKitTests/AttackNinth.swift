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
  var fast = 0.5, bad = false, floor: Double? = nil
  func ground(at: SIMD2<Double>) -> GroundEstimate? { floor.map { GroundEstimate(height: $0, slope: 0, error: 0, seenAt: SEEN.value) } }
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
private struct Upwind: FreeSpace { var room: Cell, shaft = LandingShaft.unknown, shut = true   // nothing may move towards -x
  func ground(at p: SIMD2<Double>) -> GroundEstimate? { room.ground(at: p) }
  var ceiling: Double? { 9 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { 0.3 }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft { shaft }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    shut && u.x < -0.5 && limit > 0.02 ? 0 : room.freeTravel(from: p, along: u, halfExtents: h, limit: limit) } }
private func gapDown(_ r: inout Rig, rate: Double, deeper: Double, _ push: (Double) -> V) -> Double {
  r.x.s = .neutral; var least = r.map.hi.x - r.x.p.x - r.x.hull.x
  let n = Int((0.25 + (1 + r.x.p.y + deeper)/rate)/0.005)
  for _ in 0..<n { r.x.push = push(r.x.t); r.x.tick(); least = min(least, r.map.hi.x - r.x.p.x - r.x.hull.x) }
  return least }
/// The sum, with a slower descent, a lower floor and more height than in the claim.
@Test(.enabled(if: attacks)) func nineA_sum() {
  for (what, rate, deeper, high) in [("as assumed", 0.35, 0.0, 1.0), ("as assumed, 1.9 m", 0.35, 0, 1.9), ("descends at 0.25", 0.25, 0, 1.0), ("descends at 0.25, 1.9 m", 0.25, 0, 1.9), ("floor 30 cm lower", 0.35, 0.3, 1.0), ("floor 75 cm lower, launched from a table", 0.35, 0.75, 1.0)] {
    for shut in [false, true] { for s in [0.04, 0.06, 0.09, 0.12, 0.15] {
      var hit = 0, n = 0, least = 9.0, air = 0, no = 0, at = ""
      for wall in [1.0, 1.25, 1.5, 2.0, 2.5] { for seed in 0...3 { var c = Sense(); c.step = 0.1
        var rig = Rig(Cell(lo: [-3,-0.95 - deeper,-3], hi: [wall,2.5,3], fast: 0.3, bad: true, floor: -1 - deeper), c, seed: UInt64(seed + 1))
        if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
        let m = rig.map, push: (Double) -> V = { t in [t > 8 ? s : 0, t > 0.5 && t < 3.5 ? (high - 1)/3 : 0, 0] }
        let o = fly(&rig, 120, push: push) { _, _ in idle } extra: { t, r in r.space = t > 7 && shut ? Upwind(room: m) : nil }
        n += 1; if o.contact >= 0 { air += 1; hit += 1; continue }; if o.land < 0 { no += 1; continue }
        let g = gapDown(&rig, rate: rate, deeper: deeper, push); if g < least { least = g; at = "wall \(wall) seed \(seed)" }; if g <= 0 { hit += 1 } } }
      show("9A", what, shut ? "| upwind closed" : "| open", "| wind", s, "| contacts", hit, "of", n, "in the air", air, "| no LAND", no, "| least gap cm", cm(least), at) } } } }
/// A right but late position, and a late one that does not say so.
@Test(.enabled(if: attacks)) func nineB_late() {
  for (old, hidden) in [(0.0, 0.085), (0.2, 0.085), (0.4, 0.085), (0.0, 0.25), (0.0, 0.4)] { for s in [0.06, 0.12, 0.2] {
    var hit = 0, n = 0, least = 9.0, no = 0, landed: [Double] = []
    for wall in [1.25, 1.5, 2.0] { for seed in 0...3 { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [-3,-0.95,-3], hi: [wall,2.5,3], fast: 0.3, bad: true), c, seed: UInt64(seed + 1)); rig.old = old; rig.hidden = hidden
      if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      let m = rig.map, push: (Double) -> V = { t in [t > 8 ? s : 0, 0, 0] }
      let o = fly(&rig, 120, push: push) { _, _ in idle } extra: { t, r in r.space = t > 7 ? Upwind(room: m) : nil }
      n += 1; landed.append(o.r(o.land)); if o.contact >= 0 { hit += 1; continue }; if o.land < 0 { no += 1; continue }
      let g = gapDown(&rig, rate: 0.35, deeper: 0, push); least = min(least, g); if g <= 0 { hit += 1 } } }
    show("9B late by", old, "hidden", hidden, "| wind", s, "| contacts", hit, "of", n, "| no LAND", no, "| least gap cm", cm(least), "| LAND", landed) } } }
/// Wind that starts when LAND has gone out over a proved pad. No rule can answer, this is only the size.
@Test(.enabled(if: attacks)) func nineC_descent() {
  for s in [0.06, 0.12, 0.2] { for wall in [0.5, 0.7, 1.0] { var c = Sense(); c.step = 0.1
    var rig = Rig(Cell(lo: [-3,-0.95,-3], hi: [wall,2.5,3], fast: 0.3, bad: false), c); let at = Box1(); at.value = 1e9
    let o = fly(&rig, 20) { _, _ in idle } extra: { t, r in if abs(t - 6) < 0.001 { r.cmd = .land } }
    guard o.land >= 0 else { show("9C wind in the descent", s, "wall", wall, "no LAND"); continue }
    show("9C wind in the descent", s, "| wall", wall, "| least gap cm", cm(gapDown(&rig, rate: 0.35, deeper: 0) { _ in [s,0,0] })) } } }
/// LAND while the hold copes, over something seen below and with a question open.
@Test(.enabled(if: attacks)) func nineD_needless() {
  for s in [0.02, 0.03, 0.04, 0.06, 0.09, 0.12] { for wall in [0.6, 0.8, 1.0, 1.5, 2.5] { for (kind, long) in [("lasting", 1e9), ("for 1.5 s", 1.5), ("for 3 s", 3.0)] {
    var lands = 0, near = 0, offs: [Double] = [], n = 0, wait: [Double] = []
    for seed in 0...5 { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [-3,-0.95,-3], hi: [wall,2.5,3], fast: 0.3, bad: true), c, seed: UInt64(seed + 1)); if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      let m = rig.map   // a person below, seen by the map, and a landing that waits for an answer
      let o = fly(&rig, 60, push: { t in [t > 8 && t < 8 + long ? s : 0, 0, 0] }) { _, _ in idle } extra: { t, r in r.space = Upwind(room: m, shaft: .blocked, shut: false); if abs(t - 6) < 0.001 { r.cmd = .land } }
      n += 1; if o.land >= 0 { lands += 1; wait.append(o.r(o.land - 8)); offs.append(cm(off(rig))); if off(rig) < 0.15 { near += 1 } } }
    if lands > 0 { show("9D wind", s, kind, "| wall at", wall, "| LAND over a person seen below", lands, "of", n, "| less than 15 cm off", near, "| s after the wind", wait, "| off cm", offs) } } } } }
/// Does a planned turn still happen in a light draught?
@Test(.enabled(if: attacks)) func nineE_turn() {
  for s in [0.0, 0.01, 0.02, 0.03, 0.04, 0.06] { for phase in [FlightWish.Phase.turn, .explore] { var turned: [Double] = [], lean: [Int] = [], lands: [Double] = []
    for seed in 0...3 { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [-4,-0.95,-4], hi: [4,2.5,4], fast: 0.3, bad: true), c, seed: UInt64(seed + 1)); if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      var k = 0
      let o = fly(&rig, 60, push: { t in [t > 8 ? s : 0, 0, 0] }) { t, _ in t < 10 ? idle : .init(phase: phase, turn: 0.81) } after: { d in if d.sticks.right != 0 || d.sticks.forward != 0 { k += 1 } }
      turned.append((rig.x.yaw*180/Double.pi).rounded()); lean.append(k); lands.append(o.r(o.land)) }
    show("9E draught", s, "\(phase)", "| turned degrees in 50 s", turned, "| leaning ticks", lean, "| LAND", lands) } } }
/// The metres the controller reports are wrong.
@Test(.enabled(if: attacks)) func nineF_reports() {
  typealias F = (Double) -> V
  let z: F = { _ in .zero }
  let gusts: F = { t in t > 8 && t.truncatingRemainder(dividingBy: 6) < 0.6 ? [0.2,0,0] : .zero }, swing: F = { t in t > 8 ? [0.1*sin(t*1.5),0,0] : .zero }
  for near in [0.3, 0.45, 0.6, 1.0] { for (name, slide, wind, bias) in [
    ("slide 2, controller +3", 0.02, z, 0.03), ("slide 4.5, controller +3", 0.045, z, 0.03), ("slide 2, controller +6", 0.02, z, 0.06), ("slide 4.5, controller +6", 0.045, z, 0.06), ("no slide, controller +6", 0, z, 0.06), ("no slide, controller +10", 0, z, 0.1),
    ("slide 4.5, gusts of 20", 0.045, gusts, 0), ("slide 2, gusts of 20", 0.02, gusts, 0), ("slide 4.5, air swings 10", 0.045, swing, 0), ("slide 2, air swings 10", 0.02, swing, 0), ("slide 2, lasting 6", 0.02, { t in t > 8 ? [0.06,0,0] : .zero }, 0), ("slide 4.5, lasting 6", 0.045, { t in t > 8 ? [0.06,0,0] : .zero }, 0)] as [(String, Double, F, Double)] {
    var hit = 0, lands: [Double] = [], least = 9.0, truly = 0.0
    for seed in 0...5 { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [-near,-0.95,-2.5], hi: [2.5,2.5,2.5], fast: 0.3, bad: true), c, seed: UInt64(seed + 1)); if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      let here = rig.map, wide = Cell(lo: [-2.5,-0.95,-2.5], hi: [2.5,2.5,2.5], fast: 0.3, bad: true)
      rig.dplace = { t, p in p + V(t > 8 ? slide*(t - 8) : 0,0,0) }; rig.dcamv = { t, v in v + V(t > 8 ? slide : 0,0,0) }
      if bias != 0 { rig.honest = nil; rig.c.noise = seed == 0 ? 0 : 0.02; rig.dfcv = { t, v in t > 8 ? V(((v.x + bias + 0.02*sin(t*7 + Double(seed)))*10).rounded()/10, v.y, v.z) : v } }
      var o = fly(&rig, 200, push: wind) { _, _ in idle } extra: { t, r in r.space = t > 7 ? here : wide }
      if o.contact < 0, o.land >= 0 { rig.x.s = .neutral; for _ in 0..<Int(3.1/0.005) { rig.x.push = wind(rig.x.t); rig.x.tick(); if rig.touching() { o.contact = rig.x.t; break } } }
      least = min(least, rig.x.log.reduce(9) { min($0, $1.p.x + near - 0.0855) }); truly = max(truly, furthest(rig)); lands.append(o.r(o.land)); if o.contact >= 0 { hit += 1 } }
    show("9F", name, "| wall upwind", near, "| contacts", hit, "of 6 | least gap cm", cm(least), "| truly moved cm", cm(truly), "| LAND", lands) } } }
/// Tiny steps all the time keep the sum from being asked.
@Test(.enabled(if: attacks)) func nineG_steps() {
  for every in [0.2, 0.35, 0.5, 1.0] { for (way, dir) in [("across", V(0,0,0.02)), ("downwind", V(0.02,0,0)), ("upwind", V(-0.02,0,0)), ("to and fro", V.zero)] { for s in [0.02, 0.06, 0.12] {
    var hit = 0, least = 9.0, lands: [Double] = []
    for wall in [1.0, 2.0] { for seed in 0...3 { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [-3,-0.95,-3], hi: [wall,2.5,3], fast: 0.3, bad: true), c, seed: UInt64(seed + 1)); if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      let push: (Double) -> V = { t in [t > 8 ? s : 0, 0, 0] }
      let o = fly(&rig, 200, push: push) { t, _ in let k = Int((t/every + 1e-6).rounded(.down)); guard t > 6, t - Double(k)*every < 0.049 else { return idle }
        return .init(phase: .explore, velocity: way == "to and fro" ? [0,0,k % 2 == 0 ? 0.02 : -0.02] : dir) }
      lands.append(o.r(o.land)); if o.contact >= 0 { hit += 1; continue }; if o.land < 0 { continue }
      let g = gapDown(&rig, rate: 0.35, deeper: 0, push); least = min(least, g); if g <= 0 { hit += 1 } } }
    show("9G step 2 cm/s every", every, way, "| wind", s, "| contacts", hit, "of 8 | least gap cm", cm(least), "| LAND", lands) } } } }

/// Something seen below and a draught that never ends: how long does it stay
/// up, and what ends it? Battery full at take-off, 720 s in all.
@Test(.enabled(if: attacks)) func nineH_below() {
  for proved in [false, true] { for s in [0.0, 0.03, 0.06, 0.12] { for (wall, back) in [(1.5, -3.0), (2.5, -3.0), (2.5, -0.5)] {
    var ends: [String] = [], alarm: [Double] = [], lastLean: [Double] = []
    for seed in 0...3 { var c = Sense(); c.step = 0.1
      var rig = Rig(Cell(lo: [back,-0.95,-3], hi: [wall,2.5,3], fast: 0.3, bad: true, floor: -1), c, seed: UInt64(seed + 1)); if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      if proved { rig.proofs = PlaceSimulator(seed: UInt64(seed + 3)) }
      let m = rig.map, clock = Box1(); var told = -1.0, lean = -1.0
      let o = fly(&rig, 719, push: { t in [t > 8 ? s : 0, 0, 0] }) { _, _ in idle } extra: { t, r in clock.value = t; r.space = Upwind(room: m, shaft: .blocked, shut: false) }
        after: { d in if d.helpReason == .somethingBelow, told < 0 { told = clock.value }; if d.sticks.right != 0 { lean = clock.value } }
      alarm.append(o.r(told)); lastLean.append(o.r(lean))
      ends.append(o.contact >= 0 ? "wall \(o.r(o.contact))" : o.land >= 0 ? "battery LAND \(o.r(o.land)) at \(cm(off(rig))) cm" : "up") }
    show("9H below, proofs \(proved) | wind", s, "| wall", wall, "upwind", back, "|", ends, "| alarm", alarm, "| last steering", lastLean) } } } }

/// The hold with simulated place proofs: how long it lasts, how far it goes,
/// turning or not, and what follows when the air suddenly stops.
@Test(.enabled(if: attacks)) func nineP_proofs() {
  let kinds: [(String, PlaceSimulator.Lie?)] = [("none", nil), ("honest", PlaceSimulator.Lie.none), ("wrong by 30 cm from 20 s", .wrong),
    ("every fifth 40 cm off", .jump), ("twin room", .twin), ("old picture again", .repeated), ("stop at 20 s", .stops), ("4 s late", .late), ("20 cm wide", .wide)]
  func rig(_ seed: Int, _ lie: PlaceSimulator.Lie?, _ room: Cell) -> Rig {
    var c = Sense(); c.step = 0.1
    var rig = Rig(room, c, seed: UInt64(seed + 1)); if seed > 0 { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
    rig.proofs = lie.map { PlaceSimulator($0, seed: UInt64(seed + 3)) }
    return rig
  }
  for (name, lie) in kinds { for s in [0.03, 0.06, 0.12] { for turning in [false, true] { for wall in [1.5, 2.5] {
    var hit = 0, lands: [Double] = [], far = 0.0, late = 0.0, turned: [Double] = []
    for seed in 0...3 {
      var r = rig(seed, lie, Cell(lo: [-wall,-0.95,-3], hi: [wall,2.5,3], fast: 0.3, bad: true))
      let push: (Double) -> V = { t in [t > 8 ? s : 0, 0, 0] }
      var o = fly(&r, 300, push: push) { t, _ in t < 10 || !turning ? idle : .init(phase: .explore, turn: 0.3) }
      lands.append(o.r(o.land)); far = max(far, furthest(r)); turned.append((r.x.yaw*18/Double.pi).rounded()*10)
      late = max(late, r.x.log.reduce(0) { $1.t > 30 ? max($0, hypot($1.p.x, $1.p.z)) : $0 })
      down(&r, &o, push); if o.contact >= 0 { hit += 1 } }
    show("9P hold, proofs", name, "| wind", s, turning ? "turning" : "still", "| wall", wall, "| contacts", hit, "of 4 | LAND", lands, "| furthest cm", cm(far), "after 30 s", cm(late), "| turned", turned) } } } }
  // The air stops. What the sum still pushes must fit before the wall upwind.
  for (name, lie) in kinds.prefix(4) { for s in [0.06, 0.12, 0.2] { for near in [0.24, 0.3, 0.35, 0.45, 0.6, 0.8] { for turning in [false, true] {
    var hit = 0, lands: [Double] = [], least = 9.0
    for seed in 0...6 {
      var r = rig(seed, lie, Cell(lo: [-near,-0.95,-2.5], hi: [2.5,2.5,2.5], fast: 0.3, bad: true))
      let here = r.map, wide = Cell(lo: [-2.5,-0.95,-2.5], hi: [2.5,2.5,2.5], fast: 0.3, bad: true)
      let o = fly(&r, 60, push: { t in [t > 8 && t < 25 + Double(seed) ? s : 0, 0, 0] }) { t, _ in t < 10 || !turning ? idle : .init(phase: .explore, turn: 0.3) }
        extra: { t, r in r.space = t > 7 ? here : wide }
      least = min(least, r.x.log.reduce(9) { min($0, $1.p.x + near - 0.0855) }); lands.append(o.r(o.land)); if o.contact >= 0 { hit += 1 } }
    show("9Q air stops, proofs", name, "| wind", s, turning ? "turning" : "still", "| upwind at", near, "| contacts", hit, "of 7 | least gap cm", cm(least), "| LAND", lands) } } } }
  // The camera slides in still air while the proofs tell the truth, or not.
  for (name, lie) in kinds { for slide in [0.01, 0.02, 0.03, 0.05] { for near in [0.45, 1.5] {
    var hit = 0, lands: [Double] = [], far = 0.0
    for seed in 0...3 {
      var r = rig(seed, lie, Cell(lo: [-near,-0.95,-2.5], hi: [near,2.5,2.5], fast: 0.3, bad: true))
      r.dplace = { t, p in p + V(slide*max(0, t - 8), 0, 0) }; r.dcamv = { t, v in v + V(t > 8 ? slide : 0, 0, 0) }
      let o = fly(&r, 300) { t, _ in idle }
      far = max(far, furthest(r)); lands.append(o.r(o.land)); if o.contact >= 0 { hit += 1 } }
    show("9S camera slides", slide, "proofs", name, "| walls", near, "| contacts", hit, "of 4 | LAND", lands, "| furthest cm", cm(far)) } } }
}

/// A doubt that comes back, flickers or agrees only by chance, over a slide, a
/// jump or a draught. A released landing must not fly on with a wrong place.
@Test(.enabled(if: attacks)) func nineR_doubt() {
  typealias F = (Double) -> Bool
  let doubts: [(String, F)] = [("none", { _ in false }), ("2.5 s every 12 s", { t in t > 8 && t.truncatingRemainder(dividingBy: 12) < 2.5 }),
    ("8 s every 20 s", { t in t > 8 && t.truncatingRemainder(dividingBy: 20) < 8 }), ("0.1 s in 0.5", { t in t > 8 && t.truncatingRemainder(dividingBy: 0.5) < 0.1 }),
    ("0.3 s in 1", { t in t > 8 && t.truncatingRemainder(dividingBy: 1) < 0.3 }), ("once 11 s", { t in t > 8 && t < 19 })]
  let airs: [(String, Double, Double, Double)] = [("still", 0, 0, 0), ("slide 1", 0.01, 0, 0), ("slide 3", 0.03, 0, 0), ("slide 5", 0.05, 0, 0),
    ("jump 20 cm", 0, 0.2, 0), ("jump 40 cm", 0, 0.4, 0), ("draught 3", 0, 0, 0.03), ("draught 6", 0, 0, 0.06), ("slide 2 in draught 6", 0.02, 0, 0.06)]
  for (doubt, lost) in doubts { for (air, slide, jump, wind) in airs { for legs in [false, true] { for wall in [1.5, 3.0] {
    let clock = Box1(); var hit = 0, lands: [Double] = [], wrong = 0.0, far = 0.0
    for seed in 0...3 { var c = Sense(); c.step = 0.1; c.lost = lost
      var r = Rig(Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true), c, seed: UInt64(seed + 1)); if seed > 0 { r.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      let off: (Double) -> Double = { t in slide*max(0, t - 8) + (t > 14 ? jump : 0) }
      r.dplace = { t, p in p + V(off(t), 0, 0) }; r.dcamv = { t, v in v + V(t > 8 ? slide : 0, 0, 0) }
      let o = fly(&r, 300, push: { t in [t > 8 ? wind : 0, 0, 0] }) { t, _ in .init(phase: .explore, velocity: legs ? [0, 0, Int(t/6) % 2 == 0 ? -0.15 : 0.15] : .zero) }
        extra: { t, _ in clock.value = t } after: { d in if d.sticks.right != 0 || d.sticks.forward != 0 { wrong = max(wrong, off(clock.value)) } }
      lands.append(o.r(o.land)); far = max(far, furthest(r)); if o.contact >= 0 { hit += 1 } }
    show("9R doubt", doubt, "|", air, legs ? "legs" : "hover", "| wall", wall, "| contacts", hit, "of 4 | LAND", lands, "| furthest cm", cm(far), "| camera wrong while steering cm", cm(wrong)) } } } }
}

/// The camera leaps to a twin of the place while the aircraft hovers. Then
/// legs towards the wall it believes further away, towards the edge of the
/// area, or home. Least gap of the true hull against the same with a true camera.
@Test(.enabled(if: attacks)) func nineT_leap() {
  for what in ["wall", "area", "home"] { for twin in [false, true] { for wind in [0.0, 0.03] {
    for gap in [0.0, 0.1, 0.2, 0.3, 0.4, 0.49] { for back in [false, true] {
      var least = 9.0, hit = 0, out = 0, lands: [Double] = [], went = 9.0
      for seed in 0...5 { var c = Sense(); c.step = 0.1
        let area = what == "area" ? rectangle(x: -10...1.5) : rectangle(), wall = what == "area" ? 9.0 : 1.5
        var r = Rig(Cell(lo: [-3,-0.95,-3], hi: [wall,2.5,3], fast: 0.3, bad: true), c, draft: testDraft(area), seed: UInt64(seed + 1))
        if seed > 0 { r.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
        if twin { r.proofs = PlaceSimulator(seed: UInt64(seed + 3)); r.proofs!.bias.x = -gap }
        // Before the leap the proofs are true. After half the time it may leap back.
        r.dplace = { t, p in p - V(t > 14 && !(back && t > 70) ? gap : 0, 0, 0) }
        let o = fly(&r, 140, push: { t in [t > 8 ? wind : 0, 0, 0] }) { t, _ in
          t < 25 ? idle : .init(phase: what == "home" ? .goHome : .explore, velocity: Int(t/20) % 3 == 0 ? [-0.1, 0, 0] : [0.15, 0, 0]) }
          extra: { t, r in if r.proofs != nil { r.proofs!.bias.x = t > 14 && !(back && t > 70) ? -gap : 0.015 } }
        let edge = r.x.log.reduce(9) { min($0, 1.5 - $1.p.x - 0.12) }
        least = min(least, edge); went = min(went, r.x.log.reduce(0) { max($0, $1.p.x) })
        if o.contact >= 0 { hit += 1 }; if edge < 0 { out += 1 }; lands.append(o.r(o.land)) }
      show("9T leap", gap, back ? "and back" : "stays", what, twin ? "twin proofs" : "no proofs", "| wind", wind, "| contacts", hit, "outside", out, "of 6 | least gap cm", cm(least), "| least way cm", cm(went), "| LAND", lands) } } } } }
}

/// A fix shows where the aircraft was when the picture was taken. In climb,
/// descent and legs, and while it brakes, the travel since then belongs to
/// every stop: to ceiling, floor, wall, the edge of the area and its height.
/// The older the picture says it is, the earlier it stops. A delay that
/// nobody states takes from the margin, and must not use it up.
@Test func nineU_ageOfThePicture() {
  let ways: [(String, V, Cell, Mission, (Plant) -> Double)] = [
    ("climb to the ceiling", [0, 0.6, 0], Cell(lo: [-9,-0.95,-9], hi: [9,1.2,9], fast: 0.6), testDraft(), { 1.2 - $0.p.y - $0.hull.y }),
    ("climb to the height limit", [0, 0.6, 0], Cell(fast: 0.6), testDraft(height: 2.2), { 2.2 - $0.p.y - $0.hull.y }),
    ("descent", [0, -0.6, 0], Cell(lo: [-9,-2.5,-9], hi: [9,9,9], fast: 0.6), testDraft(), { $0.p.y - $0.hull.y + 2.5 }),
    ("leg to a wall", [0.6, 0, 0], Cell(lo: [-9,-0.95,-9], hi: [2,9,9], fast: 0.6), testDraft(), { 2 - $0.p.x - $0.hull.x }),
    ("leg to the edge", [0.6, 0, 0], Cell(fast: 0.6), testDraft(rectangle(x: -10...2)), { 2 - $0.p.x - $0.hull.x })]
  for (name, way, room, draft, gap) in ways { for still in [false, true] {
    var fresh = 0.0
    for old in [0.0, 0.12, 0.24] { for hidden in [0.0, 0.055, 0.11, 0.165] {
      var least = 9.0, top = 0.0, close = 9.0, v = 0.0
      for seed in 0...3 {
        var r = Rig(room, Sense(), draft: draft, seed: UInt64(seed + 1))
        (r.hidden, r.old) = (hidden, old)
        if seed > 0 { r.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
        // On and off as well: it brakes, and starts again closer.
        for k in 0..<4000 {
          if k % 10 == 0 { _ = r.decide(r.x.t < 4 || still && Int(r.x.t / 0.7) % 2 == 0 ? .init(phase: .explore) : .init(phase: .explore, velocity: way)) }
          r.x.tick()
          v = len(r.x.v); top = max(top, v)
          let now = gap(r.x)
          least = min(least, now)
          // What is left over once it has stopped from here.
          close = min(close, now - v * v / 2.4)
        }
      }
      if old == 0, hidden == 0 { fresh = least }
      print("9U", name, still ? "on and off" : "straight", "| stated age", old, "hidden", hidden, "| top cm/s", cm(top), "| least gap cm", cm(least), "| braking from there cm", cm(close))
      #expect(top > 0.1 && close > 0.03, "\(name) age \(old) hidden \(hidden): \(close) at \(top)")
      // What is stated is paid for. What is hidden costs no more than itself.
      #expect(least > fresh - 0.02 - hidden * top, "\(name) age \(old) hidden \(hidden): \(least) instead of \(fresh)")
    } }
  } }
}

/// The camera slides to a twin of the place instead of leaping there, and the
/// proofs go along with it. From 8 cm/s it counts like a leap. Known: below
/// that it is no faster than what the controller's count hides, and proofs
/// that lie in step with the camera then pay for the steering.
@Test(.enabled(if: attacks)) func nineV_slideToATwin() {
  slideToATwin("9V slide", [0.02, 0.05, 0.08, 0.12, 0.16, 0.24, 0.4], [0.2, 0.3, 0.49], [false, true])
}
/// The same with proofs as wide as the real ones, up to the widest allowed.
@Test(.enabled(if: attacks), arguments: [0.11, 0.13, 0.15]) func nineV_wideTwin(limit: Double) {
  slideToATwin("9V wide \(limit) slide", [0.02, 0.05, 0.08], [0.3, 0.49], [true], limit: limit)
}
private func slideToATwin(_ name: String, _ paces: [Double], _ gaps: [Double], _ speeds: [Bool], limit: Double = 0.05) {
  for wind in [0.0, 0.03] { for pace in paces { for gap in gaps { for shown in speeds {
    var least = 9.0, hit = 0, lands: [Double] = []
    for seed in 0...3 { var c = Sense(); c.step = 0.1
      var r = Rig(Cell(lo: [-3,-0.95,-3], hi: [1.5,2.5,3], fast: 0.3, bad: true), c, draft: testDraft(), seed: UInt64(seed + 1))
      if seed > 0 { r.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      func slid(_ t: Double) -> Double { t < 14 ? 0 : min(gap, pace * (t - 14)) }
      r.proofs = PlaceSimulator(seed: UInt64(seed + 3))
      r.proofs!.limit = limit
      r.dplace = { t, p in p - V(slid(t), 0, 0) }
      if shown { r.dcamv = { t, v in v - V(t > 14 && slid(t) < gap ? pace : 0, 0, 0) } }
      let o = fly(&r, 140, push: { t in [t > 8 ? wind : 0, 0, 0] }) { t, _ in
        t < 40 ? idle : .init(phase: .explore, velocity: Int(t/20) % 3 == 0 ? [-0.1, 0, 0] : [0.15, 0, 0]) }
        extra: { t, r in r.proofs!.bias.x = 0.015 - slid(t) }
      least = min(least, r.x.log.reduce(9) { min($0, 1.5 - $1.p.x - 0.12) })
      if o.contact >= 0 { hit += 1 }; lands.append(o.r(o.land)) }
    show(name, pace, "to", gap, shown ? "with its speed" : "speed hidden", "| wind", wind, "| contacts", hit, "of 4 | least gap cm", cm(least), "| LAND", lands)
  } } } }
}
