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
private let SEEN = Box1()
private func prof(_ hull: V = HULL) -> DroneProfile {
  DroneProfile(model: "Simulated", simulated: true, halfExtents: hull, lens: LENS,
    gimbalRange: -1.48...1.05, fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32, takeOffSeconds: 0.1),
    flightSeconds: 720, speedCap: 3, wind: 0.45)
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
  var producer = false { didSet { f = Fixture(core: testCore(prof(), draft: kept, padPicture: producer ? .required : .notConnected)); f.prime() } }
  var battery = 90.0, pitch: Double? = nil, level = 90.0, cmd = FlightGuardCore.OperatorCommand.none, budget: Double? = 1, kept = testDraft(), stale = 0.0, appLost = 1e9, radioLost = 1e9,  frozenBattery = false, demanded = false
  init(_ map: Cell, _ c: Sense, draft: Mission = testDraft(), hull: V = HULL, seed: UInt64 = 5) {
    self.map = map; self.c = c; r = Rng(s: seed)
    kept = draft; f = Fixture(core: testCore(prof(hull), draft: draft, padPicture: .notConnected)); f.prime()
  }
  func turned(_ v: V, _ a: Double) -> V { [v.x*cos(a)-v.z*sin(a), v.y, v.x*sin(a)+v.z*cos(a)] }
  mutating func decide(_ wish: FlightWish) -> FlightGuardCore.Decision {
    let t = x.t
    let vr = min(t, (t/0.06 + 1e-9).rounded(.down)*0.06), br = min(t, (t/0.05 + 1e-9).rounded(.down)*0.05)
    if vr != lastV && vr < radioLost {
      lastV = vr; let a = x.at(vr - 0.085)
      let place = c.placeStuck ? V.zero : a.p
      let wob = V(sin(vr*1.7), 0, cos(vr*2.2)) * c.wobble
      let yaw = a.yaw + (c.wobble > 0 ? 0.008*sin(vr) : 0)
      var pose = PoseEstimate(time: 1 + vr, state: c.lost(t) ? .lost : .locked,
        body: Pose(position: place + wob, rotation: [0, sin(-yaw/2), 0, cos(yaw/2)]), error: c.position, confidence: 1)
      let v = c.cameraStuck ? V.zero : turned(a.v*c.scale + c.bias, c.turnBias)
      pose.velocity = v + V(r.g(), 0, r.g())*c.noise
      pose.velocityError = c.sigma
      pose.camera = down(place + wob)
      heldPose = pose
    }
    if br != lastB && br < radioLost {
      lastB = br; let b = x.at(br - 0.04)
      let v = turned((c.fcStuck ? V.zero : turned(b.v*c.scale + c.bias, c.turnBias)) + V(r.g(), 0, r.g())*c.noise, -b.yaw)
      func q(_ a: Double) -> Double { c.step == 0 ? a : (a/c.step).rounded()*c.step }
      if !frozenBattery { battery = level - t/7.2 }
      heldT = Telemetry(receivedAt: 1 + br, flight: .flying, motorsOn: true, batteryPercent: battery, height: 1 + b.p.y,
        velocity: [q(v.x), q(v.y), q(v.z)], attitude: [0, b.yaw + c.yawDrift*br, 0], landingDemanded: demanded)
      heldT!.gimbalPitch = pitch
    }
    SEEN.value = 1 + t - stale
    let d = f.core.step(now: 1 + t, wish: wish, pose: heldPose!, telemetry: heldT!, pictureAt: heldPose!.time,
      space: map, appAt: 1 + min(t, appLost), command: cmd, returnSeconds: budget , landingView: producer ? picture(heldPose!.time, heldPose!.body!.position, -1, 1.1, LENS) : nil)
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

private struct L: CustomStringConvertible, Flown { var land = -1.0, atX = 0.0, clear = false, why = "", contact = -1.0, reasons: [String: Int] = [:], moved = 0.0, out = -1.0
  var description: String { "LAND \((land*100).rounded()/100) at x \((atX*100).rounded()/100) \(why) contact \(contact) outside \(out) \(reasons.sorted { $0.value > $1.value }.prefix(5).map { "\($0.key):\($0.value)" })" } }
/// Flies to the first LAND. Time of reserve = level*7.2 - 144.
private func go(_ rig: inout Rig, _ seconds: Double, edge: Double = 1e9, push: (Double) -> V = { _ in .zero }, _ wish: (Double, inout Rig) -> FlightWish) -> L {
  var o = L()
  for k in 0..<Int(seconds/0.005) {
    if k % 10 == 0 {
      let w = wish(rig.x.t, &rig), d = rig.decide(w)
      o.reasons["\(d.reason)\(d.helpReason.map { "/\($0)" } ?? "")", default: 0] += 1
      if d.action == .land { o.land = rig.x.t; o.atX = rig.x.p.x; o.why = "\(d.reason) \(d.helpReason.map { "\($0)" } ?? "verified")"; break }
    }
    rig.x.push = push(rig.x.t); rig.x.tick()
    if o.contact < 0 && rig.touching() { o.contact = rig.x.t }
    if o.out < 0 && abs(rig.x.p.x) + 0.14 > edge { o.out = rig.x.t }
  }
  return o
}
private let room = Cell(lo: [-9,-1.0,-9], hi: [9,3,9])
private let rest = FlightWish(phase: .hover, gimbalPitch: -1.48)
@Test(.enabled(if: attacks)) func landA_normalEnd() {
  for producer in [false, true] { for (n, stale) in [("map fresh", 0.0), ("map 5 s old", 5.0)] {
    var rig = Rig(room, Sense()); rig.producer = producer; rig.stale = stale
    show("A home, explorer asks LAND at 5 s, producer", producer, n, go(&rig, 520) { t, _ in t < 5 ? rest : FlightWish(phase: .land, gimbalPitch: -1.48) })
    var p = Rig(room, Sense()); p.producer = producer; p.stale = stale
    show("A home, person Stop at 5 s,       producer", producer, n, go(&p, 520) { t, r in r.cmd = abs(t - 5) < 0.02 ? .stop : .none; return rest })
    var q = Rig(room, Sense()); q.producer = producer; q.stale = stale
    show("A home, person Land at 5 s,       producer", producer, n, go(&q, 520) { t, r in r.cmd = abs(t - 5) < 0.02 ? .land : .none; return rest })
  } }
  for drift in [0.02, 0.035, 0.05] { var rig = Rig(room, Sense()); rig.producer = true
    show("A explorer LAND with producer, steady drift", drift, go(&rig, 520, push: { t in [t.truncatingRemainder(dividingBy: 20) < 10 ? drift : -drift,0,0] }) { t, _ in t < 5 ? rest : FlightWish(phase: .land, gimbalPitch: -1.48) }) }
}
@Test(.enabled(if: attacks)) func landB_return() {
  // Out to x = D, wait for the threshold, then the explorer asks for home at 0.22 m/s along x.
  for D in [0.5, 1.0, 2.0, 5.0] { for extra in [0.0, 5, 8, 9, 10, 12, 15, 20] {
    var rig = Rig(room, Sense()); rig.map.bad = true
    rig.level = (144 + 60 + D/0.2)/7.2 + 0.0
    var latched = -1.0, last = 0.0
    let o = go(&rig, 200) { t, r in
      let p = r.x.p, left = r.level*7.2 - t - 144, plan = abs(p.x)/0.22 + 14 // real explorer price
      r.budget = plan + extra
      if left <= plan + extra && latched < 0 { latched = p.x }
      last = p.x
      if left > plan + extra + 0.5 { return FlightWish(phase: .explore, velocity: [max(-0.22, min(0.22, D - p.x)),0,0]) }
      return FlightWish(phase: .goHome, velocity: [-0.22,0,0]) }
    show("B D", D, "price = explorer +", extra, "threshold at x", (latched*100).rounded()/100, "end x", (last*100).rounded()/100, o)
  } }
}
@Test(.enabled(if: attacks)) func landC_wind() {
  // Explorer turns home 15 s early as in the app. Slower progress eats that. Then closes the route halfway.
  for (name, wind, wall) in [("calm",0.0,false),("head wind 3 cm/s",0.03,false),("head wind 10",0.10,false),("head wind 45",0.45,false),("side 5",-0.05,false),("route closes",0,true)] {
    for D in [3.0, 6.0] {
    var rig = Rig(room, Sense()); rig.map.bad = true; rig.level = (144 + 60 + D/0.2*2)/7.2
    var turned = -1.0, last = 0.0
    let o = go(&rig, 260, push: { _ in turned < 0 ? .zero : wind < 0 ? [0,0,-wind] : [wind,0,0] }) { t, r in
      let p = r.x.p, left = r.level*7.2 - t - 144, plan = abs(p.x)/0.22 + 14
      r.budget = plan; last = p.x
      if left <= plan + 15 && turned < 0 { turned = p.x }
      if wall && turned > 0 && p.x < D/2 { r.map.lo.x = D/2 - 1.2; r.budget = nil }
      if turned < 0 { return FlightWish(phase: .explore, velocity: [max(-0.22, min(0.22, D - p.x)),0,0]) }
      if abs(p.x) < 0.06 { return FlightWish(phase: .land, gimbalPitch: -1.48) }
      return FlightWish(phase: .goHome, velocity: [max(-0.22, -p.x),0,0]) }
    show("C", name, "D", D, "turned at", (turned*100).rounded()/100, "end x", (last*100).rounded()/100, o)
  } }
}
@Test(.enabled(if: attacks)) func landD_outside() {
  for producer in [false, true] { for route in [true, false] { for (n, phase) in [("explore", FlightWish.Phase.explore), ("land", .land)] {
    let area = testDraft(rectangle(x: -10...1.2))
    var rig = Rig(room, Sense(), draft: area); rig.producer = producer; rig.level = 26
    // blown slowly over the edge at 4 cm/s
    let o = go(&rig, 60, edge: 1.2, push: { t in t > 1 && t < 11 ? [0.15,0,0] : .zero }) { t, r in
      if t > 9 { r.budget = route ? 1 : nil }
      return t > 14 ? FlightWish(phase: phase, velocity: phase == .explore ? [-0.2,0,0] : .zero, gimbalPitch: -1.48) : rest }
    show("D outside, producer", producer, "route", route, n, "end x", (rig.x.p.x*100).rounded()/100, o)
  } } }
}
@Test(.enabled(if: attacks)) func landE_noWay() {
  for (n, wish) in [("turn", FlightWish(phase: .turn, turn: 0.5)), ("explore", FlightWish(phase: .explore, velocity: [0,0,-0.2])), ("land", FlightWish(phase: .land, gimbalPitch: -1.48))] {
    for producer in [false, true] {
    var rig = Rig(room, Sense()); rig.producer = producer; rig.level = 30; var turns = 0.0
    let o = go(&rig, 90) { t, r in if t > 3 { r.budget = nil }; turns = r.x.yaw; return t > 3 ? wish : rest }
    show("E no route,", n, "producer", producer, "yaw", (turns*100).rounded()/100, "p", rig.x.p, o)
  } }
}
@Test(.enabled(if: attacks)) func landF_takeOff() {
  // Height report differs from the camera during the climb.
  for off in [0.15, 0.21, 0.3, 0.6] {
    var f = Fixture(core: testCore(prof())); f.prime(); f.telemetry.flight = .takingOff; f.telemetry.motorsOn = true
    f.space.shaft = .unknown; f.telemetry.height = 1 + off
    var first = -1.0, why = ""
    for i in 1...200 { let t = Double(i)*0.05; f.telemetry.flight = t < 5 ? .takingOff : .flying
      let d = f.step(t); if d.action == .land { first = t; why = "\(d.reason)"; break } }
    show("F climb, height off by", off, "LAND at", first, why)
  }
}
@Test(.enabled(if: attacks)) func landG_states() {
  // Aircraft order, silence, radio loss, position loss begin at 20 s in each state. Also Stop and Land.
  let events = ["aircraft","app","radio","lock","stop","land","landHere"]
  for state in ["pad look","no route","way home","hold","explore"] { for e in events {
    var s = Sense(); if e == "lock" { s.lost = { $0 > 20 } }
    var rig = Rig(room, s); rig.map.bad = true; rig.level = 40; var back = 0, moved = 0.0, x20 = V.zero
    if state == "way home" { rig.level = (144 + 17 + 27)/7.2 }
    let o = go(&rig, 190) { t, r in
      if e == "aircraft" && t > 20 { r.demanded = t < 20.4 }
      if e == "app" { r.appLost = 20 }
      if e == "radio" { r.radioLost = 20 }
      r.cmd = abs(t - 20.05) < 0.01 ? (e == "stop" ? .stop : e == "land" ? .land : e == "landHere" ? .landHere : .none) : .none
      if t < 20.3 { x20 = r.x.p } else { moved = max(moved, far(r.x.p, x20)); back += 1 }
      switch state {
      case "pad look": return FlightWish(phase: t < 5 ? .hover : .land, gimbalPitch: -1.48)
      case "no route": if t > 5 { r.budget = nil }; return FlightWish(phase: .explore, velocity: [0.2,0,0])
      case "way home": r.budget = t < 17 ? 1 : 28; return FlightWish(phase: t < 17 ? .explore : .goHome, velocity: [t < 17 ? 0.11 : -0.22,0,0])
      case "hold": if abs(t - 5) < 0.02 { r.cmd = .stop }; return FlightWish(phase: .explore, velocity: [0.2,0,0])
      default: return FlightWish(phase: .explore, velocity: [t > 20 ? 0.1 : 0.05,0,0]) } }
    show("G", state, e, "moved after", (moved*100).rounded()/100, o)
  } }
}
@Test(.enabled(if: attacks)) func landH_random() {
  var r = Rng(s: 77), late = 0.0, bad = 0, contacts = 0, outs = 0, revoked = 0, blind = 0, n = 0, wallMin = 9.0, first = ""
  for ep in 0..<160 {
    let edge = 1.5 + r.n()*2
    let area = testDraft(rectangle(x: -10...edge))
    var m = room; m.bad = r.n() < 0.5; m.lo.z = -(1.2 + 2*r.n()); m.hi.z = 1.2 + 2*r.n()
    var s = Sense(); s.noise = 0.002
    var rig = Rig(m, s, draft: area, seed: UInt64(ep + 1)); rig.producer = r.n() < 0.4
    rig.level = 20 + 8*r.n(); let limit = rig.level*7.2 - 144
    var w = rest, next = 0.0, pressed = -1.0, pressStop = false
    var q = r; var at = V.zero
    let o = go(&rig, 70, edge: edge, push: { t in [0.02*sin(t),0,0.02*cos(t*0.7)] }) { t, x in
      if t >= next { next = t + (q.n() < 0.5 ? 0.05 : 3*q.n())
        w = FlightWish(phase: [.hover,.explore,.goHome,.land,.done,.turn,.explore,.goHome][Int(q.n()*8)], velocity: [0.4*q.pm(),0.1*q.pm(),0.4*q.pm()], turn: q.n() < 0.3 ? q.pm() : 0, gimbalPitch: q.n() < 0.7 ? -1.48 : 0)
        x.budget = q.n() < 0.2 ? nil : q.n()*25
        if q.n() < 0.004 && pressed < 0 { pressed = t; pressStop = q.n() < 0.5; x.cmd = pressStop ? .stop : .land; at = x.x.p } }
      if pressed >= 0 && pressStop && t > pressed + 1.5 && far(x.x.p, at) > 0.5 { revoked += 1; pressed = -2 }
      return w }
    r = q; n += 1
    if o.land < 0 { if limit < 70 { bad += 1; if first == "" { first = "no land ep \(ep) \(o)" } } } else { late = max(late, o.land - limit); if o.why.contains("Unverified") && o.land < limit - 0.2 { blind += 1; if first == "" { first = "early blind ep \(ep) limit \(limit) \(o)" } } }
    if o.contact >= 0 { contacts += 1 }; if o.out >= 0 { outs += 1 }
  }
  _ = wallMin
  show("H flights", n, "LAND after the reserve by at most", late, "never landed", bad, "blind before the reserve", blind, "contacts", contacts, "outside", outs, "Stop revoked", revoked, first)
}

private func picture(_ time: Double, _ p: V, _ floor: Double, _ half: Double, _ lens: Lens, yaw: Bool = false, w: Int = 64, h: Int = 64, noise: Int = 0, source: LandingSurface.Source = .spin) -> LandingView? {
  var px: [UInt8] = (0..<(w*h)).map { (($0 % w) + $0 / w).isMultiple(of: 2) ? 80 : 160 }
  let ref: [UInt8?] = px.map { $0 }
  if noise != 0 { px[(h/2)*w + w/2] = UInt8(Int(px[(h/2)*w + w/2]) + noise) }
  let s = LandingSurface(source: source, centre: [p.x, floor, p.z], halfWidth: half, error: 0.01, slope: 0, relief: 0.01, clearThrough: 9, minimumReturns: 2)
  return LandingView(surface: s, drift: 0.01, camera: down(p), picture: CameraFrame(time: time, width: w, height: h, luma: px, lens: lens), reference: ref)
}
@Test(.enabled(if: attacks)) func landI_height() {
  let lens = Lens(fx: 0.55, fy: 0.55*16/9, cx: 0.5, cy: 0.5, calibrated: true) // the simulator's own camera
  for (n, e, s, age) in [("best", 0.0, 0.0, 0.0), ("good", 0.01, 0.01, 0.06), ("typical", 0.01, 0.02, 0.1), ("poor", 0.03, 0.05, 0.12)] {
    var lowest = -1.0
    for cm in 20...220 {
      let y = Double(cm)/100 - 1
      var prof1 = prof(); prof1 = DroneProfile(model: "Simulated", simulated: true, halfExtents: HULL, lens: lens, gimbalRange: -1.48...1.05, fullStick: prof1.fullStick, flightSeconds: 720, speedCap: 3, wind: 0.45)
      var f = Fixture(core: testCore(prof1, padPicture: .required)); f.prime(); f.telemetry.velocity = .zero
      var tt = 1.35, h = 0.0
      while h < Double(cm)/100 - 0.3 { h += 0.3; tt += 0.25; f.pose.body?.position.y = h - 1; f.telemetry.height = h; f.pose.time = tt; f.telemetry.receivedAt = tt; f.pose.camera = down([0,h-1,0])
        _ = f.core.step(now: tt, wish: rest, pose: f.pose, telemetry: f.telemetry, pictureAt: tt, space: f.space, appAt: tt, returnSeconds: 1) }
      let T = tt + 0.25
      f.pose.body?.position.y = y; f.telemetry.height = Double(cm)/100
      f.pose.error = e; f.pose.velocityError = s; f.pose.velocity = .zero
      var ok = false
      for k in 0...80 { let half = 0.3 + Double(k)*0.01
        guard let v = picture(T, [0,y,0], -1, half, lens, w: 96, h: 54) else { break }
        f.pose.camera = down([0,y,0]); f.pose.time = T; f.telemetry.receivedAt = T
        var g = f; if g.core.step(now: T + age, wish: rest, pose: g.pose, telemetry: g.telemetry, pictureAt: T, space: g.space, appAt: T + age, command: .stop, returnSeconds: 1, landingView: v).action == .land { ok = true; break } }
      if ok { lowest = Double(cm)/100; break }
    }
    show("I lowest height at which a perfect picture can prove the pad:", n, "sigma", e, s, "age", age, "->", lowest, "m")
  }
  show("I one grey level of noise in one pixel accepted:", picture(2, .zero, -1, 0.5, LENS, noise: 1) != nil, " clean:", picture(2, .zero, -1, 0.5, LENS) != nil)
}
@Test(.enabled(if: attacks)) func landK_replay() {
  // Something arrives right after the picture. Same picture shown again until it is too old.
  var lastOK = 0.0
  for i in 0...14 { let age = Double(i)*0.05
    var f = Fixture(core: testCore(prof())); f.prime(); f.showPad = false; f.pose.camera = down(.zero); f.pose.time = 2; f.telemetry.receivedAt = 2 + age; f.space.seen = 2; f.pose.velocityError = 0.01
    if f.core.step(now: 2 + age, wish: rest, pose: f.pose, telemetry: f.telemetry, pictureAt: 2, space: f.space, appAt: 2 + age, command: .stop, returnSeconds: 1, landingView: picture(2, .zero, -1, 1.2, LENS)).action == .land { lastOK = age } }
  show("K oldest picture that commits a landing", lastOK, "s")
}


/// Fly out, hover, then at the threshold go home. extra = seconds added to the explorer's own price.
@Test(.enabled(if: attacks)) func landM_return() {
  for wind in [0.0, 0.02, 0.05, 0.1] { for D in [1.0, 3.0, 5.0] { for extra in [0.0, 5, 8, 9, 10, 15, 25] where wind == 0 || extra == 15 || extra == 25 {
    var rig = Rig(room, Sense()); rig.map.bad = true
    let plan = D/0.22 + 14; rig.level = (144 + 40 + D/0.2 + plan + extra)/7.2
    var latched = -1.0, last = 0.0, home = -1.0, left0 = 0.0
    let o = go(&rig, 260, push: { _ in latched >= 0 ? [wind,0,0] : .zero }) { t, r in
      let p = r.x.p, left = r.level*7.2 - t - 144; last = p.x
      if left <= plan + extra && latched < 0 { latched = p.x; left0 = left }
      r.budget = latched >= 0 ? abs(p.x)/0.22 + 14 + extra : plan + extra
      if latched >= 0 && abs(p.x) < 0.11 && home < 0 { home = t }
      if latched < 0 { return FlightWish(phase: .explore, velocity: [max(-0.22, min(0.22, D - p.x)),0,0]) }
      return FlightWish(phase: .goHome, velocity: [-0.22,0,0]) }
    show("M wind", wind, "D", D, "extra", extra, "spare at threshold", left0.rounded(), "threshold at x", (latched*100).rounded()/100, "home at", home, "end x", (last*100).rounded()/100, o)
  } } }
}
@Test(.enabled(if: attacks)) func landN_wayHomeEvents() {
  for e in ["none","aircraft","app","radio","lock","stop","land","landHere","edge","wall","jump"] {
    var s = Sense(); if e == "lock" { s.lost = { $0 > 34 } }
    var rig = Rig(room, s); rig.map.bad = true; let D = 3.0; rig.level = (144 + 30 + 50)/7.2
    var x20 = V.zero, moved = 0.0, x0 = 0.0
    let o = go(&rig, 120) { t, r in
      if t > 34 { if e == "aircraft" { r.demanded = t < 34.4 }; if e == "app" { r.appLost = 34 }; if e == "radio" { r.radioLost = 34 }
        if e == "edge" { r.f.core.withdrawArea("yard") }; if e == "wall" { r.map.lo.x = 0.6 } }
      r.cmd = abs(t - 34.05) < 0.01 ? (e == "stop" ? .stop : e == "land" ? .land : e == "landHere" ? .landHere : .none) : .none
      if t < 34 { x0 = r.x.p.x }; if t < 34.8 { x20 = r.x.p } else { moved = max(moved, far(r.x.p, x20)) }
      r.budget = t < 30 ? 1 : 51
      return t < 30 ? FlightWish(phase: .explore, velocity: [max(-0.22, min(0.22, D - r.x.p.x)),0,0]) : FlightWish(phase: .explore, velocity: [0.3,0,0.3], turn: 1) }
    show("N way home,", e, "x at event", (x0*100).rounded()/100, "moved later", (moved*100).rounded()/100, "end", (rig.x.p.x*100).rounded()/100, (rig.x.p.z*100).rounded()/100, o)
  }
}
@Test(.enabled(if: attacks)) func landO_toggle() {
  // LAND and hover alternate, or LAND and explore. Room proven, map stale, pitch down.
  for (n, period, on) in [("hover 3.05/0.05", 3.1, 3.05), ("hover 1.45/0.05", 1.5, 1.45), ("hover 0.7/0.05", 0.75, 0.7)] {
    var rig = Rig(room, Sense()); rig.map.bad = true; rig.level = 32; rig.pitch = -1.48; var far1 = 0.0
    let o = go(&rig, 100) { t, r in far1 = max(far1, abs(r.x.p.x)); return FlightWish(phase: t < 3 || t.truncatingRemainder(dividingBy: period) > on ? .hover : .land, gimbalPitch: -1.48) }
    show("O toggle", n, "farthest", (far1*100).rounded()/100, "reserve at", rig.level*7.2 - 144, o)
  }
}
@Test(.enabled(if: attacks)) func landP_outsideLand() {
  // Already outside with a proven pad below: does an explorer LAND wish commit out there?
  for route in [true, false] { for producer in [true, false] {
    var rig = Rig(room, Sense(), draft: testDraft(rectangle(x: -10...1.2))); rig.producer = producer; rig.level = 26
    let o = go(&rig, 60, edge: 1.2, push: { t in t > 1 && t < 13 ? [0.15,0,0] : .zero }) { t, r in if t > 9 { r.budget = route ? 1 : nil }
      return t > 12 ? FlightWish(phase: .land, gimbalPitch: -1.48) : FlightWish(phase: .hover, gimbalPitch: -1.48) }
    show("P LAND wish outside, route", route, "producer", producer, "end x", (rig.x.p.x*100).rounded()/100, o) } }
}
@Test(.enabled(if: attacks)) func landJ_confirm() {
  // Verified LAND at 1 m. The aircraft stops at 0.3 m and asks for confirmation; the pad stays empty.
  for (n, seenAge) in [("map fresh", 0.0), ("map from 0.6 s ago", 0.6)] {
    var f = Fixture(core: testCore(prof())); f.prime(); f.pose.velocityError = 0.01
    
    var log = ""
    func at(_ t: Double, _ y: Double) -> FlightGuardCore.Decision {
      f.pose.body?.position.y = y; f.telemetry.height = y + 1; f.telemetry.receivedAt = 1 + t; f.pose.time = 1 + t
      f.space.shaft = .clear(surfaceHeight: -1, seenAt: 1 + t - (t > 4 ? seenAge : 0)); f.pose.camera = down([0,y,0])
      return f.core.step(now: 1 + t, wish: FlightWish(phase: .land), pose: f.pose, telemetry: f.telemetry, pictureAt: 1 + t, space: f.space, appAt: 1 + t, returnSeconds: 1 , landingView: picture(1 + t, f.pose.body!.position, -1, 1.1, LENS)) }
    var confirmed = -1.0, forced = -1.0, lands = 0
    for i in 1...1200 { let t = Double(i)*0.05
      f.telemetry.flight = t < 1.5 ? .flying : .landing
      let y = t < 1.5 ? 0 : max(-0.7, -0.35*(t - 1.5))
      f.telemetry.confirmationRequestedAt = y <= -0.7 ? 1 + t : nil
      f.telemetry.velocity = y > -0.7 && t >= 1.5 ? [0,-0.35,0] : .zero
      let d = at(t, y); if d.action == .land { lands += 1; if lands == 1 { f.core.landAccepted(at: 1 + t + 0.01) }; if log == "" { log = "first LAND \(t) \(d.reason)" } }
      if d.action == .confirmLanding && confirmed < 0 { confirmed = t }
      if d.action == .forceLand && forced < 0 { forced = t } }
    show("J confirmation at 0.3 m,", n, log, "LANDs", lands, "confirmed at", confirmed, "forced at", forced)
  }
}
@Test(.enabled(if: attacks)) func landL_afterLand() {
  // The pad becomes blocked after LAND and during the descent.
  var f = Fixture(core: testCore(prof())); f.prime(); f.pose.velocityError = 0.01
  var log: [String] = []
  for i in 1...160 { let t = Double(i)*0.05
    f.telemetry.receivedAt = 1 + t; f.pose.time = 1 + t; f.pose.camera = down(.zero)
    f.telemetry.flight = t < 2 ? .flying : .landing
    f.space.shaft = t < 1 ? .clear(surfaceHeight: -1, seenAt: 1 + t) : .blocked
    let d = f.core.step(now: 1 + t, wish: FlightWish(phase: .land), pose: f.pose, telemetry: f.telemetry, pictureAt: 1 + t, space: f.space, appAt: 1 + t, returnSeconds: 1 , landingView: picture(1 + t, f.pose.body!.position, -1, 1.1, LENS))
    if d.action != .none { log.append("\(t) \(d.action) \(d.reason) \(d.helpReason.map { "\($0)" } ?? "clear")") } }
  show("L pad blocked at 1 s, aircraft reports landing from 2 s:", log)
}

private func far(_ a: V, _ b: V) -> Double { let d = a - b; return (d*d).sum().squareRoot() }
