import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSimulated
@testable import DroneSupport

@Test func confirmationIsLimited() {
  let side = 0.85
  let rise = 1.32
  let p = P(0, 0.032, 0)
  let h = P(0.6, 0.45, 0.6)
  let end = p + P(0, rise, 0)
  let claim = Confirmation(pad: p, side: side, top: 1.9)
  #expect(claim.encloses(p, end, h))
  #expect(!claim.encloses(p, end + P(0, 0.01, 0), h))
  #expect(!claim.encloses(p, end, h + P(0, 0.2, 0)))
  #expect(!claim.encloses(p, end, h + P(1, 0, 1)))
  #expect(!claim.encloses(p, end + P(0.26, 0, 0), h))
}

@Test func passCells() throws {
  guard let root = ProcessInfo.processInfo.environment["PHONE_HAND"] else { return }
  for name in ["homes", "factory", "ranch"] {
    for seed in 1...(name == "homes" ? 8 : 18) {
      let site = try Site(name, seed: UInt64(seed))
      let w = site.world
      let p = w.launch.position
      let column = try Column(root, name, w)
      let air = Set(column.air(p))
      var guaranteed = Set<Key>()
      var touched = Set<Key>()
      var worst = 0.0
      for i in 0...1500 {
        let time = Double(i) / 100
        let hand = Pass.pose(p, time)
        let reported = Pass.report(w, time)
        let error = Pass.error(time)
        worst = max(worst, error)
        #expect(SpinRegistration.length(reported.position - hand.position) <= error)
        for (pose, erosion) in [(reported, error), (hand, 0.0)] {
          let half = Pass.half - erosion
          let lo = Key(pose.position - half)
          let hi = Key(pose.position + half)
          guard lo.x <= hi.x, lo.y <= hi.y, lo.z <= hi.z else { continue }
          for x in lo.x...hi.x {
            for y in lo.y...hi.y {
              for z in lo.z...hi.z {
                let k = Key(x, y, z)
                if air.contains(k) {
                  if erosion == 0 { touched.insert(k) } else { guaranteed.insert(k) }
                }
              }
            }
          }
        }
      }
      #expect(guaranteed.isSubset(of: touched))
      print("hand", name, seed, air.count, touched.count, guaranteed.count, worst)
      let lines = air.subtracting(guaranteed).sorted().map { "\($0.x) \($0.y) \($0.z)" }
      try lines.joined(separator: "\n").write(
        toFile: root + "/\(name)-\(seed)/untouched.txt", atomically: true, encoding: .utf8)
    }
  }
}

// Same 40 centre positions across objects. The optical test receives
// matching sensor pictures. Material IDs and boxes are available only to
// the renderer and the scorer.
private func trial(_ kind: String, _ seed: Int) throws {
  var world = SimulatedWorld(home: 0, seed: UInt64(seed))
  let pad = world.launch.position
  let ceiling = SimBox([-3, 2.8, -3], [3, 2.9, 3], .plaster, 0xe9dfce)
  world.boxes = [world.boxes[0], ceiling]
  let blank = try Site("fixture", fixture: world)
  let x = (Double((17 * seed) % 40) - 19.5) * 0.019
  let z = (Double((11 * seed + 5) % 41) - 20) * 0.019
  let y = 0.38 + Double(23 * seed % 40) * 0.026
  var h: P
  var finish = SimBox.Finish.oak
  var colour = 0x8a6937
  switch kind {
  case "lamp":
    h = [0.12, 0.10, 0.12]
    finish = .light
    colour = 0xffeac4
  case "edge": h = [0.30, 0.009, 0.035]
  case "door":
    h = [0.21, 0.30, 0.01]
    finish = .plaster
    colour = 0xe9dfce
  case "branch": h = [0.25, 0.014, 0.015]
  case "cord":
    h = [0.30, 0.004, 0.004]
    finish = .blank
    colour = 0x313131
  case "pole":
    h = [0.0175, 0.29, 0.0175]
    finish = .blank
    colour = 0xe9dfce
  default:
    h = [0.25, 0.005, 0.17]
    finish = .glass
    colour = 0x98bbc4
  }
  if seed % 2 == 0 { h = P(h.z, h.y, h.x) }
  let centre = pad + P(x, y, z)
  let object = SimBox(centre - h, centre + h, finish, colour)
  world.boxes.append(object)
  let site = try Site("fixture", fixture: world)
  var stop = 15.0
  for i in 0..<1500 {
    let t = Double(i) / 100
    if object.intersects(
      from: Pass.pose(pad, t).position, to: Pass.pose(pad, t + 0.01).position,
      halfExtents: Pass.half)
    {
      stop = t
      break
    }
  }
  var frames = Pass.images(site, until: stop)
  if kind == "glass" {
    // Simulated transmission, not measured optical constants. Split the
    // tests between invisible glass and partial returns with faint contrast.
    let prior = Pass.images(blank, until: stop)
    for i in frames.indices {
      if seed <= 20 {
        frames[i] = prior[i]
        continue
      }
      let bg = prior[i].picture.luma
      let fg = frames[i].picture.luma
      frames[i].picture.luma = zip(bg, fg).map { UInt8((19 * Int($0) + Int($1)) / 20) }
      for j in frames[i].depth.metres.indices where (j * 19 + i * 41 + seed * 11) % 100 < 65 {
        frames[i].depth.metres[j] = prior[i].depth.metres[j]
      }
    }
  }
  // A false alarm on the ceiling cannot count as a detected lamp.
  var found = [Int]()
  for pictures in [false, true] {
    let evidence = Pass.objections(frames, pad: pad, side: 0.7, top: 1.9, pictures: pictures)
    let yes = evidence.contains {
      let q = $0.point
      let p = Pass.pose(pad, $0.time).position
      return object.distance(from: q) <= 0.04 && object.intersects(from: p, to: q + (q - p) * 0.05)
    }
    found.append(yes ? 1 : 0)
    found.append(evidence.isEmpty ? 0 : 1)
  }
  // Wrong confirmation counterfactual. Integrate the virtual takeoff
  // servo on its 10 ms clock, still air. No guard or aircraft commands.
  var height = 0.0
  var speed = 0.0
  var contact = -1.0
  var first = -1.0
  let body = SimulatedWorld.profile.halfExtents
  for i in 0...300 {
    let t = Double(i) * 0.01
    let a = pad + P(0, height, 0)
    if i % 5 == 0 && first < 0 && !(kind == "glass" && seed <= 20) {
      // Optimistic upper bound: even one ray within the forward frustum.
      let far = a.z - object.low.z
      if far > 0 {
        let hw = far / (2 * SimulatedWorld.lens.fx)
        let hh = far / (2 * SimulatedWorld.lens.fy)
        if abs(centre.x - a.x) <= hw + h.x && abs(centre.y - a.y) <= hh + h.y { first = t }
      }
    }
    speed += (min(0.6, 3 * (1.2 - height)) - speed) * 0.01 / 0.16
    height += 0.01 * speed
    if object.intersects(from: a, to: pad + P(0, height, 0), halfExtents: body) {
      contact = t + 0.01
      break
    }
    if height > 1.17 { break }
  }
  print(
    "objection", kind, seed, found[0], found[2], found[1], found[3], stop, contact, height, speed,
    0.08 * speed * speed, first)
}

@Test func objectionAudit() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_OBJECTS"] == "1" else { return }
  try await withThrowingTaskGroup(of: Void.self) { group in
    for worker in 0..<3 {
      group.addTask {
        for seed in stride(from: 1 + worker, through: 40, by: 3) {
          for kind in ["lamp", "edge", "door", "branch", "cord", "pole", "glass"] {
            try trial(kind, seed)
          }
        }
      }
    }
    try await group.waitForAll()
  }
}
