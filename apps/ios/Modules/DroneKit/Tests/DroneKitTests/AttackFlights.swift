import Foundation
import Testing
@testable import DroneKit

/// The reviewer's attack flights. They print numbers and take minutes, so
/// they run only with DRONE_ATTACKS set. See Experiments/CLOUD.md.
let attacks = ProcessInfo.processInfo.environment["DRONE_ATTACKS"] != nil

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
  var marks = false
  var f: Fixture, x = Plant(), c = Sense(), map: Cell, r = Rng(s: 5)
  var heldPose: PoseEstimate?, heldT: Telemetry?, lastV = -1.0, lastB = -1.0
  var producer = false { didSet { f = Fixture(core: testCore(prof(), draft: kept, padPicture: producer ? .required : .notConnected)); f.prime() } }
  var battery = 90.0, pitch: Double? = nil, level = 90.0, cmd = FlightGuardCore.OperatorCommand.none, budget: Double? = 1, kept = testDraft(), stale = 0.0, appLost = 1e9, radioLost = 1e9,  frozenBattery = false, demanded = false, space: (any FreeSpace)?, see = true, honest: Honest?, every = 0.06, dh: (Double) -> Double = { _ in 0 }, dyaw: (Double) -> Double = { _ in 0 }, dfcv: (Double, V) -> V = { $1 }, dcamv: (Double, V) -> V = { $1 }, dplace: (Double, V) -> V = { $1 }
  init(_ map: Cell, _ c: Sense, draft: Mission = testDraft(), hull: V = HULL, seed: UInt64 = 5) {
    self.map = map; self.c = c; r = Rng(s: seed)
    kept = draft; f = Fixture(core: testCore(prof(hull), draft: draft, padPicture: .notConnected)); f.prime()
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
      space: space ?? map, appAt: 1 + min(t, appLost), command: cmd, returnSeconds: budget, landingView: producer && see ? picture(heldPose!.time, heldPose!.body!.position, -1, 0.95, LENS) : nil, pictureMark: marks ? (c.placeStuck ? 7 : UInt64(t*1000)) : nil)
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

private func picture(_ time: Double, _ p: V, _ floor: Double, _ half: Double, _ lens: Lens, yaw: Bool = false, w: Int = 64, h: Int = 64, noise: Int = 0, source: LandingSurface.Source = .spin) -> LandingView? {
  var px: [UInt8] = (0..<(w*h)).map { (($0 % w) + $0 / w).isMultiple(of: 2) ? 80 : 160 }
  let ref: [UInt8?] = px.map { $0 }
  if noise != 0 { px[(h/2)*w + w/2] = UInt8(Int(px[(h/2)*w + w/2]) + noise) }
  let s = LandingSurface(source: source, centre: [p.x, floor, p.z], halfWidth: half, error: 0.01, slope: 0, relief: 0.01, clearThrough: 9, minimumReturns: 2)
  return LandingView(surface: s, drift: 0.01, camera: down(p), picture: CameraFrame(time: time, width: w, height: h, luma: px, lens: lens), reference: ref)
}

private let REQ = [false, true]
private func MODE(_ r: inout Rig, _ b: Bool) { r.producer = b }

private struct Bend: FreeSpace {   // only straight legs along x or z are proved
  var inner = wide
  var ceiling: Double? { 9 }
  func speedLimit(at p: SIMD3<Double>, along u: SIMD3<Double>) -> Double { 0.3 }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft { .unknown }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    if limit > 0.6 && abs(u.x) > 0.12 && abs(u.z) > 0.12 { return 0 }
    return inner.freeTravel(from: p, along: u, halfExtents: h, limit: limit) } }
private let small = Cell(lo: [-2.5,-0.95,-2.5], hi: [2.5,1.6,2.5], fast: 0.3, bad: true)
/// Honest sway ends where it began, but rounding adds about 4 cm/s to the
/// controller's sum. It is charged, and a 5 m room is full after 40 s. A sway
/// of 6 cm/s can look like a camera that leaps, and then lands from 16.9 s on.
@Test func thirdA_swayIsHeld() {
  SECONDS.value = 2400
  defer { SECONDS.value = 720 }
  for sway in [0.06, 0.12] { for stop in [false, true] { for seed in 1...6 {
    var c = Sense(); c.noise = 0.003
    var rig = Rig(small, c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: 0)
    let o = fly(&rig, 1200, push: { t in [sway*sin(t*0.6),0,sway*cos(t*0.5)] }) { _, _ in idle }
      extra: { t, r in if stop && abs(t - 5) < 0.02 { r.cmd = .stop } }
    // At 12 cm/s the sway alone is 40 by 48 cm wide, 62 cm from corner to
    // corner, and the hover place is set near one end. Half a metre off means
    // down, so a landing before 28 s needs an aircraft truly that far away.
    let start = rig.x.log.reduce((V.zero, 0.0)) { let d = far($1.p, rig.x.p); return d > $0.1 ? ($1.p, d) : $0 }.1
    #expect(o.contact < 0 && (o.land < 0 || o.land > (sway == 0.06 ? 16 : 28) || (sway == 0.12 && start > 0.5)),
      "sway \(sway) seed \(seed) stop \(stop): LAND \(o.land), \(start) m from its furthest place")
  } } }
}
@Test(.enabled(if: attacks)) func thirdA_honest() {
  SECONDS.value = 2400
  for (name, map) in [("large", wide), ("room 5 m", small)] { for mode in ["hover","tour","stopped"] { for scene in 0..<3 { for sway in [0.01, 0.06, 0.12] {
    if sway > 0.01 && (scene > 0 || name == "large" || mode == "tour") { continue }
    var lands: [Double] = [], spells = 0, ticks = 0, moves = 0, hits = 0
    for seed in 1...6 { var c = Sense(); c.noise = 0.003
      var rig = Rig(map, c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: scene)
      let o = fly(&rig, 1200, push: { t in [sway*sin(t*0.6),0,sway*cos(t*0.5)] }) { t, r in mode == "tour" ? tour(t) : idle }
        extra: { t, r in if mode == "stopped" && abs(t - 5) < 0.02 { r.cmd = .stop } }
      lands.append(o.land.rounded()); ticks += o.staleTicks; spells += o.runs; moves += o.moves; if o.contact >= 0 { hits += 1 } }
    show("3A honest", name, mode, "scene", scene, "sway", sway, "LAND at", lands, "stale ticks", ticks, "spells", spells, "moves", moves, "contacts", hits)
  } } } }
  SECONDS.value = 720
}
@Test(.enabled(if: attacks)) func thirdB_lost() {
  for (place, map) in [("open", wide), ("wall 2.5", small)] { for real in [false, true] { for speed in [0.02, 0.045, 0.06, 0.07, 0.09, 0.12, 0.2, 0.45] { for ang in [0.0, 45.0] {
    var c = Sense(); c.step = 0.1; c.lost = { $0 > 5 }
    var m = map; if place == "open" { m.lo = [-90,-0.95,-90]; m.hi = [90,4,90] }
    var rig = Rig(m, c, draft: testDraft(rectangle(x: -100...100, z: -100...100))); if real { rig.honest = Honest(seed: 3, scene: 0) }
    let a = ang*Double.pi/180
    let o = fly(&rig, 620, from: 5, push: { t in V(cos(a),0,sin(a))*(t > 5 ? speed*min(1, (t-5)/2) : 0) }) { _, _ in idle }
    show("3B lost", place, real ? "honest" : "rounded", "drift", speed, "angle", ang, "LAND", o.r(o.land), "contact", o.r(o.contact), "gone", o.r(far(rig.x.p, .zero)), "m")
  } } } }
  for (n, up) in [("up 0.07", 0.07), ("up 0.2", 0.2)] { var c = Sense(); c.step = 0.1; c.lost = { $0 > 5 }; var rig = Rig(small, c)
    let o = fly(&rig, 620, from: 5, push: { t in [0, t > 5 ? up : 0, 0] }) { _, _ in idle }; show("3B lost, vertical", n, o, "y", o.r(rig.x.p.y)) }
  for d in [0.12, 0.3] { var c = Sense(); c.lost = { $0 > 5 }; var rig = Rig(small, c); rig.dfcv = { t, v in t > 5 ? .zero : v }
    let o = fly(&rig, 620, from: 5, push: { t in [t > 5 ? d : 0,0,0] }) { _, _ in idle }; show("3B lost, controller speed stuck at zero, drift", d, o) }
  for (n, f) in [("circling 60 deg/s", { (t: Double) in V(cos(t*1.05),0,sin(t*1.05))*0.2 + V(0.06,0,0) }), ("0.15 for .9 of each s", { t in V(t.truncatingRemainder(dividingBy: 1) < 0.9 ? 0.15 : 0.0,0,0) }), ("zigzag 0.2 at +-50 deg", { t in V(cos(0.87),0,(Int(t/0.9) % 2 == 0 ? 1 : -1)*sin(0.87))*0.2 })] as [(String, (Double) -> V)] {
    var c = Sense(); c.step = 0.1; c.lost = { $0 > 5 }; var rig = Rig(small, c)
    let o = fly(&rig, 620, from: 5, push: { t in t > 5 ? f(t) : .zero }) { _, _ in idle }; show("3B lost, drift", n, o, "gone", o.r(far(rig.x.p, .zero))) }
}
@Test(.enabled(if: attacks)) func thirdC_flicker() {
  for (lost, seen) in [(1.9, 0.25), (1.9, 0.4), (5.0, 0.4), (10.0, 0.4), (0.2, 0.15)] { for d in [0.03, 0.07] {
    var c = Sense(); c.step = 0.1; c.lost = { t in t > 5 && (t - 5).truncatingRemainder(dividingBy: lost + seen) < lost }
    var rig = Rig(small, c); let o = fly(&rig, 620, from: 5, push: { t in [t > 5 ? d : 0,0,0] }) { _, _ in idle }
    show("3C flicker lost", lost, "seen", seen, "drift", d, o, "gone", o.r(far(rig.x.p, .zero))) } }
}
/// A refused return that loses ground goes down. It never blows on to the wall.
@Test func thirdD_windReturn() {
  for wind in [0.0, 0.02, 0.05, 0.08] { for D in [2.0, 5.0, 8.0] { for early in [15.0, 5.0, 0.0] {
    var m = wide; m.lo = [-12,-0.95,-9]; m.hi = [12,4,9]
    var rig = Rig(m, Sense(), draft: testDraft(rectangle(x: -12...12, z: -12...12))); let plan = D/0.22 + 14
    rig.level = (144 + 35 + D/0.2 + plan + early)/7.2; var turned = false, gate = 0.0
    let o = fly(&rig, 300, push: { _ in turned ? [wind,0,0] : .zero }) { t, r in
      let p = r.x.p, left = r.level*7.2 - t - 144
      if left <= plan + early + 0.01 { turned = true }; gate = left
      if !turned { return FlightWish(phase: .explore, velocity: [max(-0.22, min(0.22, D - p.x)),0,0]) }
      return abs(p.x) < 0.06 ? FlightWish(phase: .hover) : FlightWish(phase: .goHome, velocity: [max(-0.22, -p.x),0,0]) }
      extra: { t, r in r.budget = abs(r.x.p.x)/0.22 + 14 }
    _ = gate; do { show("3D straight wind", wind, "D", D, "starts", early, "s before the explorer's price: LAND", o.r(o.land), "at x", o.r(rig.x.p.x), "contact", o.r(o.contact)) }
    #expect(o.land >= 0 && o.contact < 0 && rig.x.p.x < D + 1, "wind \(wind) from \(D), \(early) s early: LAND \(o.land) at x \(rig.x.p.x)")
  } } }
}
@Test(.enabled(if: attacks)) func thirdD_return() {
  for early in [15.0, 10, 7, 4, 2] { for lose in [0.0, 5.0] {
    var rig = Rig(wide, Sense()); rig.space = Bend(); let D = 3.0
    rig.level = (144 + 60 + 2*D/0.2 + 2*D/0.22 + 16 + early)/7.2; var turned = false, wait = 0.0
    let o = fly(&rig, 300) { t, r in let p = r.x.p, left = r.level*7.2 - t - 144
      if left <= 2*D/0.22 + 16 + early && !turned { turned = true; wait = t + lose }
      if !turned { return abs(p.z - D) > 0.03 && abs(p.x) < 0.1 ? FlightWish(phase: .explore, velocity: [0,0,max(-0.22,min(0.22,D-p.z))]) : FlightWish(phase: .explore, velocity: [max(-0.22,min(0.22,D-p.x)),0,0]) }
      if t < wait { return idle }
      if abs(p.x) > 0.05 && p.z > 0.5 { return FlightWish(phase: .goHome, velocity: [max(-0.22,-p.x),0,0]) }
      return abs(p.z) < 0.06 ? idle : FlightWish(phase: .goHome, velocity: [0,0,max(-0.22,-p.z)]) }
      extra: { t, r in let p = r.x.p; r.budget = turned && abs(p.x) < 0.06 ? abs(p.z)/0.22 + 14 : (abs(p.x) + abs(p.z))/0.22 + 16 }
    show("3D round a corner, starts", early, "s early, loses", lose, "s: LAND", o.r(o.land), "at x", o.r(rig.x.p.x), "z", o.r(rig.x.p.z), "contact", o.r(o.contact)) } }
}
/// Floor beneath the drone is fresh only where the simulator's own camera can see it at the pitch the guard commanded.
private final class Floor: FreeSpace, @unchecked Sendable {
  var seen = [Double](repeating: -9, count: 41*41), pitch = 0.0, now = 0.0
  var ceiling: Double? { 4 }
  func speedLimit(at p: SIMD3<Double>, along u: SIMD3<Double>) -> Double { 0.3 }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double { p.y + u.y*limit - h.y > -1 && p.y + u.y*limit + h.y < 4 ? limit : 0 }
  func look(_ p: V, _ yaw: Double, _ t: Double) { for i in 0..<41 { for j in 0..<41 {
    let x = Double(i-20)*0.05 - p.x, z = Double(j-20)*0.05 - p.z, y = -1 - p.y
    let f = x*sin(yaw) - z*cos(yaw), r = x*cos(yaw) + z*sin(yaw)
    let depth = f*cos(pitch) + y*sin(pitch), up = -f*sin(pitch) + y*cos(pitch)
    if depth > 0.1 && abs(r/depth)*0.55 < 0.5 && abs(up/depth)*0.55*16/9 < 0.5 { seen[i*41+j] = t } } } }
  func fresh(_ p: V, _ h: Double) -> Double { var o = 1e9; for i in 0..<41 { for j in 0..<41 where abs(Double(i-20)*0.05 - p.x) <= h && abs(Double(j-20)*0.05 - p.z) <= h { o = min(o, seen[i*41+j]) } }; return o }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft { let s = fresh(p, h.x); return s < 0 ? .unknown : .clear(surfaceHeight: -1, seenAt: s) }
}
@Test(.enabled(if: attacks)) func thirdE_padCamera() {
  for required in REQ { for (name, blind) in [("clean", 0.0), ("first look spoiled for 2 s", 2.0)] { for height in [1.3, 1.45, 1.9] {
    let floor = Floor(); var c = Sense(); c.sigma = 0.01
    var rig = Rig(wide, c); MODE(&rig, required); rig.space = floor; var cmd = 0.0, asked = -1.0, steep = 0.0, low = 0.0
    let o = fly(&rig, 520, { t, r in
      if t > 10 && asked < 0 { asked = t }
      if t < 10 { return FlightWish(phase: .goHome, velocity: [0,max(-0.25,min(0.25,height-1-r.x.p.y)),0], gimbalPitch: -1.48) }
      return FlightWish(phase: .land, gimbalPitch: -1.48) },
      extra: { t, r in floor.pitch += max(-0.075, min(0.075, cmd - floor.pitch)); if t > 10 { low = min(low, floor.pitch); if floor.pitch < -1.4 { steep += 0.05 } }
        r.pitch = floor.pitch; if blind == 0 || t < 10 || t > 10 + blind { floor.look(r.x.p, r.x.yaw, 1 + t) }
        r.see = floor.fresh(r.x.p, 0.62) >= 1 + t - 0.1 }, after: { d in if let p = d.gimbalPitch { cmd = p } })
    show("3E", required ? "picture required" : "map only", name, "height", height, "asked at 10, LAND", o.r(o.land), "lowest pitch deg", (low*57.3).rounded(), "seconds at the bottom stop", o.r(steep), "contact", o.r(o.contact)) } } }
}
@Test(.enabled(if: attacks)) func thirdF_noRoute() {
  for real in [false, true] { var c = Sense(); c.step = 0.1; var rig = Rig(wide, c); if real { rig.honest = Honest(seed: 3, scene: 0) }
    let o = fly(&rig, 120) { t, r in t > 5 ? FlightWish(phase: .turn, turn: 0.5) : idle } extra: { t, r in if t > 5 { r.budget = nil } }
    show("3F no route, turn wish 115 s,", real ? "honest" : "rounded", "yaw deg", (rig.x.yaw*57.3).rounded(), o) }
}

/// Lost position for good at 5 s, then followed to the floor.
@Test(.enabled(if: attacks)) func fourth_walls() {
  for real in [false, true] { for wall in [1.0, 2.5, 5.0] { for speed in [0.0, 0.02, 0.07, 0.12, 0.45] { for ang in [0.0, 45.0] {
    var worst = (land: -1.0, gone: 0.0, contacts: 0, late: 0.0), first = 99.0, gap = 9.0, asked = 99.0
    for seed in 1...6 {
      let m = Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true)
      var c = Sense(); c.step = 0.1; c.lost = { $0 > 5 }
      var rig = Rig(m, c, seed: UInt64(seed)); if real { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      let a = ang*Double.pi/180
      let push: (Double) -> V = { t in V(cos(a),0,sin(a))*(t > 5 ? speed*min(1, (t-5)/0.5) : 0) }
      var o = Q(), flag = 99.0
      for k in 0..<Int(120/0.005) {
        if k % 10 == 0 { let d = rig.decide(idle), t = rig.x.t
          if t > 5 && d.landing { flag = min(flag, t - 5) }
          if d.action == .land { o.land = t - 5; break } }
        rig.x.push = push(rig.x.t); rig.x.tick()
        if rig.touching() { o.contact = rig.x.t - 5; break }
      }
      if o.land >= 0 && o.contact < 0 {
        rig.x.s = .neutral
        for k in 0..<Int((0.25 + 1/0.35)/0.005) {
          rig.x.push = push(rig.x.t); rig.x.tick()
          if k > 50 { rig.x.p.y -= 0.35*0.005 }
          let p = rig.x.p, h = rig.x.hull
          if abs(p.x) + h.x >= wall || abs(p.z) + h.z >= wall { o.contact = rig.x.t - 5; break }
        }
      }
      if o.contact >= 0 { worst.contacts += 1 }
      worst.late = max(worst.late, o.land); first = min(first, o.land); asked = min(asked, flag)
      worst.gone = max(worst.gone, hypot(rig.x.p.x, rig.x.p.z))
      gap = min(gap, wall - max(abs(rig.x.p.x) + rig.x.hull.x, abs(rig.x.p.z) + rig.x.hull.z))
    }
    func r(_ a: Double) -> Double { (a*100).rounded()/100 }
    show("4W", real ? "honest" : "rounded", "wall", wall, "drift", speed, "angle", Int(ang), "asks", r(asked), "LAND", r(first), "to", r(worst.late), "gone at touchdown", r(worst.gone), "least gap", r(gap), "contacts", worst.contacts, "/ 6")
  } } } }
}
/// Lost in the middle of a slow leg, back after three seconds: no LAND.
@Test(.enabled(if: attacks)) func fourth_cruise() {
  for v in [0.1, 0.2, 0.3] { for gone in [1.0, 3.0] {
    var lands = 0, on = 0
    for seed in 1...6 {
      var c = Sense(); c.lost = { $0 > 9 && $0 < 9 + gone }
      var rig = Rig(wide, c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: 0)
      let o = fly(&rig, 40) { t, _ in t < 5 ? idle : FlightWish(phase: .explore, velocity: [v,0,0]) } after: { d in }
      if o.land >= 0 { lands += 1 }; if o.moves > 60 { on += 1 }
    }
    show("4C lost on a leg of", v, "for", gone, "s: LAND", lands, "/ 6, flew on", on, "/ 6")
  } }
}
/// Recorded flicker: many short losses, some of one to five seconds.
@Test(.enabled(if: attacks)) func fourth_flicker() {
  SECONDS.value = 1200; defer { SECONDS.value = 720 }
  let kinds: [(String, ClosedRange<Double>, ClosedRange<Double>, Double)] = [
    ("22 a minute", 0.05...0.5, 0.3...4.7, 0), ("bursts", 0.05...0.5, 0.2...0.8, 0),
    ("22 a minute, 1 in 20 of 1-5 s", 0.05...0.5, 0.3...4.7, 0.05)]
  for (name, short, seen, long) in kinds { for wall in [1.0, 2.5] { for real in [false, true] { for speed in [0.0, 0.02, 0.07, 0.12, 0.45] {
    flicker("4F", name, short, seen, long, wall, real, speed)
  } } } }
}
/// Around the one flight that touched during its descent.
@Test(.enabled(if: attacks)) func fourth_flickerNeighbours() {
  SECONDS.value = 1200; defer { SECONDS.value = 720 }
  for rate in [10.0, 20, 30] { for wall in [0.8, 1, 1.25, 1.5] { for real in [false, true] { for speed in [0.01, 0.06, 0.09, 0.12, 0.15] {
    flicker("4N", "\(Int(rate)) a minute", 0.05...0.5, 0.3...(120/rate - 0.85), 0, wall, real, speed)
  } } } }
}
private func flicker(_ label: String, _ name: String, _ short: ClosedRange<Double>, _ seen: ClosedRange<Double>, _ long: Double, _ wall: Double, _ real: Bool, _ speed: Double) {
    var lands: [Double] = [], contacts = 0, before = 0, gone = 0.0, gap = 9.0
    for seed in 1...6 {
      var g = Rng(s: UInt64(seed)*97), edges: [(Double, Double)] = [], t = 5.0
      while t < 620 { let l = g.n() < long ? 1 + 4*g.n() : short.lowerBound + (short.upperBound - short.lowerBound)*g.n()
        edges.append((t, t + l)); t += l + seen.lowerBound + (seen.upperBound - seen.lowerBound)*g.n() }
      let spans = edges, m = Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true)
      var c = Sense(); c.step = 0.1; c.lost = { t in
        var lo = 0, hi = spans.count
        while lo < hi { let mid = (lo + hi)/2; if spans[mid].0 <= t { lo = mid + 1 } else { hi = mid } }
        return lo > 0 && t < spans[lo-1].1 }
      var rig = Rig(m, c, seed: UInt64(seed)); if real { rig.honest = Honest(seed: UInt64(seed), scene: seed % 3) }
      let push: (Double) -> V = { t in V(1,0,0)*(t > 5 ? speed*min(1, (t-5)/0.5) : 0) }
      var o = fly(&rig, 605, from: 5, push: push) { _, _ in idle }
      if o.contact >= 0 { before += 1 }
      if o.land >= 0 && o.contact < 0 { rig.x.s = .neutral
        for k in 0..<Int((0.25 + 1/0.35)/0.005) { rig.x.push = push(rig.x.t); rig.x.tick(); if k > 50 { rig.x.p.y -= 0.35*0.005 }
          if abs(rig.x.p.x) + rig.x.hull.x >= wall { o.contact = 1; break } } }
      if o.contact >= 0 { contacts += 1 }; lands.append(o.r(o.land)); gone = max(gone, abs(rig.x.p.x)); gap = min(gap, wall - abs(rig.x.p.x) - rig.x.hull.x)
    }
    show(label, name, "wall", wall, real ? "honest" : "rounded", "drift", speed, "LAND", lands, "drifted", (gone*100).rounded()/100, "least gap", (gap*100).rounded()/100, "contacts", contacts, "of which in the air", before)
}

/// A stuck camera behind honest readings: held on the miss, down before the wall.
@Test(.enabled(if: attacks)) func fourth_frozen() {
  for marks in [false, true] { for wall in [1.0, 2.5] { for speed in [0.03, 0.05, 0.07, 0.12, 0.45] {
    var lands: [Double] = [], contacts = 0
    for seed in 1...6 {
      let m = Cell(lo: [-wall,-0.95,-wall], hi: [wall,2.5,wall], fast: 0.3, bad: true)
      var c = Sense(); c.cameraStuck = true; c.placeStuck = true
      var rig = Rig(m, c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: seed % 3); rig.marks = marks
      let push: (Double) -> V = { t in V(1,0,0)*(t > 5 ? speed*min(1, (t-5)/0.5) : 0) }
      var o = fly(&rig, 300, from: 5, push: push) { _, _ in idle }
      if o.land >= 0 && o.contact < 0 { rig.x.s = .neutral
        for k in 0..<Int((0.25 + 1/0.35)/0.005) { rig.x.push = push(rig.x.t); rig.x.tick(); if k > 50 { rig.x.p.y -= 0.35*0.005 }
          if abs(rig.x.p.x) + rig.x.hull.x >= wall { o.contact = 1; break } } }
      if o.contact >= 0 { contacts += 1 }; lands.append(o.r(o.land))
    }
    show("4Z frozen camera", marks ? "same pixels seen" : "pixels not checked", "wall", wall, "drift", speed, "LAND", lands, "contacts", contacts)
  } } }
}
/// Healthy camera, nobody correcting a slow draught.
@Test(.enabled(if: attacks)) func fourth_healthy() {
  for speed in [0.0, 0.01, 0.02, 0.04, 0.07] { var lands: [Double] = [], gone = 0.0
    for seed in 1...6 { var c = Sense(); c.noise = 0.003
      var rig = Rig(small, c, seed: UInt64(seed)); rig.honest = Honest(seed: UInt64(seed), scene: 0)
      let o = fly(&rig, 300, from: 5, push: { t in [t > 5 ? speed : 0,0,0] }) { _, _ in idle }
      lands.append(o.r(o.land)); gone = max(gone, abs(rig.x.p.x)) }
    show("4H healthy camera drift", speed, "LAND", lands, "gone", (gone*100).rounded()/100) }
}
