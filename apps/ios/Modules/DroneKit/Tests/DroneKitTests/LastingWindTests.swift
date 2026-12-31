import Foundation
import Testing
@testable import DroneKit
// Independent review plant. Retain its slower expiry and inject a
// residual AFTER the velocity controller, independent of the force tests.
private typealias V = SIMD3<Double>
private struct Box { var lo: V; var hi: V }
private struct Map: FreeSpace {
  var boxes: [Box]; var fast = 3.0
  var ceiling: Double? { 9 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { fast }
  func hits(_ a: V, _ b: V, _ h: V) -> Bool {
    boxes.contains { x in
      var s = 0.0, e = 1.0
      for i in 0..<3 {
        let d = b[i]-a[i], l = x.lo[i]-h[i]-a[i], r = x.hi[i]+h[i]-a[i]
        if d == 0 { if l > 0 || r < 0 { return false } }
        else { s = max(s, (d>0 ? l:r)/d); e = min(e, (d>0 ? r:l)/d); if e < s { return false } }
      }
      return true
    }
  }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    hits(p, p + u*limit, h) ? 0 : limit
  }
}
private func prof() -> DroneProfile {
  DroneProfile(model: "Simulated", simulated: true, halfExtents: DroneProfile.neo2HalfExtents, lens: testProfile.lens,
    gimbalRange: -1.48...1.05, fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32),
    flightSeconds: 720, speedCap: 3, wind: 0.45)
}
private struct Snap { var t: Double; var p, v: V; var yaw: Double }
/// True outline is always the DJI one, without the 5 mm tolerance.
private struct Plant {
  var t = 0.0, p = V.zero, v = V.zero, yaw = 0.0, w = 0.0, lag = SIMD4<Double>.zero
  var gust = V.zero
  var sent: [(Double, Sticks)] = [], log: [Snap] = []
  let delivery: Double
  init(_ d: Double) { delivery = d; log = [Snap(t: -9, p: .zero, v: .zero, yaw: 0)] }
  var hull: V { let c = abs(cos(yaw)), s = abs(sin(yaw)); return [0.0855*c+0.0835*s, 0.027, 0.0855*s+0.0835*c] }
  mutating func tick(_ map: Map) -> Bool {
    let dt = 0.005
    t += dt
    let s = sent.last { $0.0 + delivery <= t }
    let i = s.map { t - $0.0 - delivery <= 0.25 ? $0.1 : .neutral } ?? .neutral
    lag += (SIMD4(i.right, i.up, i.forward, i.turn) - lag) * (dt/0.075)
    w += (lag.w - w) * (dt/0.12); yaw += w*dt
    let x = 3*lag.x, z = 3*lag.z
    let target = V(x*cos(yaw)+z*sin(yaw), 0.8*lag.y, x*sin(yaw)-z*cos(yaw))
    v += (target - v) * (dt/0.16)
    let old = p; p += (v + gust)*dt
    log.append(Snap(t: t, p: p, v: v + gust, yaw: yaw))
    return map.hits(old, p, hull)
  }
  func at(_ x: Double) -> Snap { log.last { $0.t <= x } ?? log[0] }
}
private func body(_ v: V, _ y: Double) -> V { [v.x*cos(y)+v.z*sin(y), v.y, -v.x*sin(y)+v.z*cos(y)] }
private func decide(_ f: inout Fixture, _ x: Plant, _ map: Map) -> FlightGuardCore.Decision {
  // 60 ms video, 85 ms capture lag, stamped at receipt. Telemetry 50 ms with 40 ms lag.
  let vr = (x.t/0.06 + 1e-9).rounded(.down)*0.06
  let a = x.at(vr - 0.085), b = x.at(x.t - 0.04)
  f.pose.time = 1 + vr
  f.pose.body = Pose(position: a.p, rotation: [0, sin(-a.yaw/2), 0, cos(a.yaw/2)])
  f.pose.velocity = a.v
  f.telemetry.velocity = body(b.v, b.yaw)
  f.telemetry.attitude = [0, b.yaw, 0]
  f.telemetry.height = 1 + b.p.y
  f.telemetry.receivedAt = 1 + x.t
  return f.core.step(now: 1 + x.t, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
    pictureAt: f.pose.time, space: map, appAt: 1 + x.t, returnSeconds: 1)
}
@Test func reviewDraft() {
  for width in [0.87, 1.0, 1.2, 1.46] { for (speed, dur) in [(0.45,0.5),(0.45,0.65),(0.45,0.8),(0.45,1.0),(0.45,3.0),(0.30,3.0),(0.15,5.0),(0.361,0.65),(0.45,8.0),(0.30,8.0),(0.15,8.0)] {
    let h = width/2
    let map = Map(boxes: [Box(lo: [h,-5,-0.06], hi: [5,5,0.06]), Box(lo: [-5,-5,-0.06], hi: [-h,5,0.06])])
    var f = Fixture(core: testCore(prof())); f.pose.velocityError = 0.01; f.prime()
    var x = Plant(0.0)
    var entered = false, onset = -1.0, hit = -1.0, against = 0, moving = 0, last = "", maxStick = 0.0
    for k in 0..<1600 {
      if k % 10 == 0 {
        // Carry on, and steer straight back to the middle once pushed.
        let q = x.at(x.t - 0.04)
        f.wish = .init(phase: .explore, velocity: onset < 0 || abs(q.p.x) < 0.02 ? [0,0,-0.3] : [-0.5*(q.p.x > 0 ? 1.0 : -1.0), 0, 0])
        let d = decide(&f, x, map)
        x.sent.append((x.t, d.sticks))
        if d.sticks.forward > 0 { entered = true; if onset < 0 { maxStick = max(maxStick, 3*d.sticks.forward) } }
        if onset >= 0 { if d.sticks.right < 0 { against += 1 }; if d.sticks != .neutral { moving += 1 }; last = "\(d.reason)" }
      }
      if onset < 0 && entered && x.t > 0.3 { onset = x.t }
      x.gust = onset >= 0 && x.t - onset < dur ? [speed,0,0] : .zero
      if x.tick(map) { hit = x.t - onset; break }
    }
    #expect(!entered && hit < 0, "width \(width), speed \(speed), duration \(dur)")
    print("DRAFT width", width, "push", speed, "for", dur, "entry", entered, "v", maxStick,
      "contact@", hit, "end", x.p, "corrective", against, "any", moving, last)
  } }
}
private struct Rng { var s: UInt64
  mutating func n() -> Double { s = s &* 6364136223846793005 &+ 1442695040888963407; return Double(s >> 11) * 0x1p-53 }
  mutating func flat() -> V { let a = n()*2 * Double.pi; return [cos(a),0,sin(a)] } }
@Test func reviewClosedLoop() {
  for (name, wind, delivery, pulse) in [("calm",0.0,0.0,0.0),("calm late",0.0,0.1,0.0),("gust",0.45,0.0,0.35),("gust late",0.45,0.1,0.35)] {
    var r = Rng(s: 77), hits = 0, moves = 0, first = ""
    for ep in 0..<400 {
      var boxes: [Box] = []
      for _ in 0..<7 {
        let c = r.flat() * (0.5 + 2.5*r.n()); let s = 0.05 + 0.5*r.n(), u = 0.05 + 0.5*r.n()
        let b = Box(lo: [c.x-s,-5,c.z-u], hi: [c.x+s,5,c.z+u])
        if !Map(boxes: [b]).hits(.zero, .zero, V(repeating: 0.44)) { boxes.append(b) }
      }
      let map = Map(boxes: boxes)
      var f = Fixture(core: testCore(prof())); f.pose.velocityError = 0.01; f.prime()
      var x = Plant(delivery), dir = V.zero, gust = V.zero, until = 0.0, next = 0.0, wturn = 0.0
      sim: for k in 0..<1200 {
        if k % 10 == 0 {
          if x.t >= next {
            next = x.t + [0.05, 0.1, 0.3, 1.5][Int(r.n()*4)]
            let z = r.n()
            wturn = z < 0.2 ? (r.n() < 0.5 ? 1 : -1) : 0
            dir = z < 0.3 ? .zero : r.flat() * (0.05 + 2*r.n()*r.n())
            if wind > 0, x.t >= until + 1 { gust = r.flat()*wind; until = x.t + pulse }
          }
          f.wish = wturn != 0 ? .init(phase: .turn, turn: wturn) : .init(phase: dir == .zero ? .hover : .explore, velocity: dir)
          let d = decide(&f, x, map)
          if d.landing { break sim }
          x.sent.append((x.t, d.sticks))
          if d.sticks.right != 0 || d.sticks.forward != 0 { moves += 1 }
        }
        x.gust = x.t < until ? gust : .zero
        if x.tick(map) {
          hits += 1; if first == "" { first = "ep \(ep) t \(x.t) p \(x.p) v \(x.v) yaw \(x.yaw) gust \(x.gust)" }
          break sim
        }
      }
    }
    #expect(hits == 0, "\(name) \(first)")
    #expect(moves > 0)
    print("LOOP", name, "moves", moves, "contacts", hits, first)
  }
}

@Test func reviewForcedEntryDoesNotStopAtNeutral() {
  // Negative controls. Place the aircraft at mid-door and apply drift
  // without waiting for an (illegal) forward command. Run until impact.
  for width in [0.87, 1.0, 1.2, 1.46] {
    let h = width / 2
    let map = Map(boxes: [Box(lo: [h,-5,-0.06], hi: [5,5,0.06]),
      Box(lo: [-5,-5,-0.06], hi: [-h,5,0.06])])
    for speed in [0.15, 0.30, 0.45] {
      var x = Plant(0.1)
      x.gust = [speed, 0, 0]
      while x.t < 8 && !x.tick(map) {}
      let predicted = (h - 0.0855) / speed
      #expect(x.t >= predicted - 1e-10 && x.t <= predicted + 0.00501)
    }
  }
}

@Test func reviewSingleWallRetreatAndLastingPush() {
  let map = Map(boxes: [Box(lo: [1.5,-3,-5], hi: [2,3,5])])
  for wind in [0.0, 0.45] {
    var f = Fixture(core: testCore(prof()))
    f.pose.velocityError = 0.01
    f.prime()
    var x = Plant(0.1), corrections = 0
    x.gust = [wind,0,0]
    for tick in 0..<1000 {
      if tick % 10 == 0 {
        f.wish = .init(phase: .explore, velocity: [-0.5,0,0])
        let d = decide(&f, x, map)
        if d.sticks.right < 0 { corrections += 1 }
        x.sent.append((x.t, d.sticks))
      }
      if x.tick(map) { break }
    }
    print("Single wall residual", wind, "time", x.t, "x", x.p.x, "away", corrections)
    if wind == 0 { #expect(corrections > 0 && x.p.x < 0) }
    // An arbitrary residual at the starting position is a forced
    // exposure. Keep this counterexample visible without claiming
    // that a neutral command can rescue an already drifting vehicle.
    if wind > 0 { #expect(x.t < 5 && x.p.x > 1.4) }
  }
}

@Test func reviewStraightAfterFastTurnChargesTheWholeTurningTail() {
  var f = Fixture(core: testCore(prof()))
  f.pose.velocityError = 0.01
  f.prime()
  f.pose.velocity = .zero
  f.wish = .init(phase: .turn, turn: 1)
  #expect(f.step(0).sticks.turn == 1)
  f.wish = .init(phase: .explore, velocity: [0, 0, -0.5])
  // A probe of the whole stop is observable before the guard inspects
  // room air or tries any shortened speed.
  final class Probe: FreeSpace, @unchecked Sendable {
    let lock = NSLock()
    var first: V?
    var ceiling: Double? { 9 }
    func freeTravel(from p: V, along u: V, halfExtents h: V, limit: Double) -> Double {
      lock.withLock { if first == nil && u.z == -1 { first = h } }
      return limit
    }
  }
  let map = Probe()
  f.pose.time = 1.05
  f.telemetry.receivedAt = 1.05
  let d = f.core.step(now: 1.05, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
    pictureAt: 1.05, space: map, appAt: 1.05, returnSeconds: 1)
  #expect(d.sticks.forward > 0)
  let stop = 0.5 * 0.35 + 0.25 / 1.8
  let fixed = prof().sweptBody(heading: 0, age: 0, rate: 1, tilt: 0)
  let proof = f.pose.sweepBound(age: 0, speed: 0.5, braking: 0.9, wind: 0.45)
  let spread = (map.first?.x ?? 0) - fixed.x - 0.08 - proof
  #expect(spread >= stop * sin(0.15 + 0.085 + 0.35 + 0.075 + 0.12) - 1e-10)
}

@Test func anUnarrestedDriftCallsForHelpInsteadOfAReversal() {
  var f = Fixture(core: testCore(prof()))
  f.prime()
  f.pose.velocityError = 0.01
  f.pose.velocity = [0.15, 0, 0]
  f.telemetry.velocity = f.pose.velocity
  f.wish = .init(phase: .explore, velocity: [-0.5, 0, 0])
  var room = TransitionRoom()
  room.high.x = 1.5
  let result = issueTransition(f, room: room)
  #expect(result.sticks == .neutral && result.helpReason == .uncontrolledDrift)
}
