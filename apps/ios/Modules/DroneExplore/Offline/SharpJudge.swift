import DroneKit
import DroneSimulated
import Foundation

/// Runs solely on the scorer side. At the ordinary 4 Hz scoring instants,
/// replay the same judges using only sharp frames. Total speed bounds the
/// lateral component. Quaternions include the gimbal and body rotation.
final class SharpJudge {
  private var last: (time: Double, camera: Pose)?
  private var surface: Surface?
  private var room: RoomCoverage?
  private var frames = 0
  private var blurred = 0
  private var sheet: ContactSheet?
  private var reachable: ContactSheet?
  private(set) var frozen: ReachScore?
  func prepare(_ world: SimulatedWorld, mission: Mission) throws {
    let mask = try ReachScore(world, mission: mission)
    frozen = mask
    if ProcessInfo.processInfo.environment["DRONE_ROOM_TOUR"] == "4" { feed = FeedSheet(mask) }
    var faces = mask.faces
    for key in faces.buckets.keys { faces.buckets[key]?.removeAll { !mask.inside($0) } }
    reachable = ContactSheet(faces, world)
  }

  private var feed: FeedSheet?
  func reportFeed() { feed?.report() }

  private var logged = false

  func sample(_ e: Exposure, tick: Int, scoring: Bool, original: Surface?, footprint: RoomCoverage?)
  {
    defer { last = (e.time, e.camera) }
    if surface == nil {
      surface = original
      if let original { sheet = ContactSheet(original, e.world) }
      room = footprint
    }
    guard let last, e.time > last.time else { return }
    let dot = abs((last.camera.rotation * e.camera.rotation).sum())
    let rate = 2 * acos(min(1, dot)) / (e.time - last.time)
    // The file selector sees actual 10 Hz captures only. Bound every scored
    // distance by the minimum eligible patch range. Intersect with received
    // picture IDs offline so a dropped frame cannot enter the selection.
    if tick.isMultiple(of: 2) {
      let limit = 3840 * SimulatedWorld.lens.fx / 120 * (e.velocity.norm / 0.35 + rate)
      if limit <= 1 { print("ROOM_FILE", tick / 2, limit) }
    }
    guard scoring else { return }
    let pixels = 3840 * SimulatedWorld.lens.fx / 120 * (e.velocity.norm / 0.5 + rate)
    frames += 1
    reachable?.expose(e, tick: tick, rate: rate, nearBlur: pixels > 1, v1: true)
    sheet?.expose(e, tick: tick, rate: rate, nearBlur: pixels > 1)
    if pixels.isFinite && pixels <= 1 {
      surface?.observe(e)
      room?.observe(e)
    } else {
      blurred += 1
    }
    print(
      "ROOM_SHARP", tick, frames, blurred, pixels, surface?.coverage ?? 0, room?.score.close ?? 0)
  }
}

/// A separate contact sheet. Keep the first bearing independently for
/// each selection. All visible samples enter the blur denominator, even
/// when the patch already has two witnesses.
struct ContactSheet {
  struct Entry {
    var patch: Surface.Patch
    var kind: String
    var first, firstSharp: P?
    var done = false
    var sharp = false
  }
  var list = [Entry]()
  var total = 0.0, seen = 0.0, clear = 0.0
  var observations = 0, blurred = 0, near = 0

  init(_ original: Surface, _ world: SimulatedWorld) {
    for patch in original.remaining {
      let c = patch.centre
      let kind: String
      if abs(c.y) < 0.001 {
        kind = "floor"
      } else if abs(c.y - world.space.ceiling) < 0.001 {
        kind = "ceiling"
      } else if let door = world.doorway, abs(c.z - door.z) < 0.2, abs(c.x - door.x) < 0.85 {
        kind = "doorway"
      } else if world.boxes.contains(where: {
        $0.low.y == 0 && $0.high.y >= 1.75 && $0.distance(from: c) < 0.001
      }) {
        kind = "wall"
      } else {
        kind = "furniture"
      }
      list.append(Entry(patch: patch, kind: kind))
      total += patch.area
    }
  }

  mutating func expose(_ e: Exposure, tick: Int, rate: Double, nearBlur: Bool, v1: Bool = false) {
    let lens = SimulatedWorld.lens
    let c = e.camera
    let x = c.rotate([1, 0, 0])
    let y = c.rotate([0, 1, 0])
    let z = c.rotate([0, 0, -1])
    let objects = e.world.boxes.dropFirst().filter { $0.distance(from: c.position) <= 5.001 }
    let threshold = cos(15 * Double.pi / 180)
    var usable = 0
    for i in list.indices {
      let p = list[i].patch
      let d = p.centre - c.position
      let depth = (z * d).sum()
      guard abs((x * d).sum()) * lens.fx < depth * 0.5,
        abs((y * d).sum()) * lens.fy < depth * 0.5,
        let ray = p.visible(c.position, objects)
      else { continue }
      observations += 1
      if nearBlur { near += 1 }
      if let a = list[i].first {
        if !list[i].done && (a * ray).sum() <= threshold {
          list[i].done = true
          seen += p.area
        }
      } else {
        list[i].first = ray
      }
      let smear = 3840 * lens.fx / 120 * (e.velocity.norm / d.norm + rate)
      guard smear <= 1 else {
        blurred += 1
        continue
      }
      usable += 1
      if let a = list[i].firstSharp {
        if !list[i].sharp && (a * ray).sum() <= threshold {
          list[i].sharp = true
          clear += p.area
        }
      } else {
        list[i].firstSharp = ray
      }
    }
    print(
      v1 ? "ROOM_V1" : "ROOM_PATCH", tick, observations, near, blurred, seen / total, clear / total,
      usable)
    if tick % 20 == 0 {
      var parts = [String: SIMD4<Double>]()
      for row in list {
        let reason = row.done ? (row.sharp ? 3 : 2) : (row.first == nil ? 0 : 1)
        parts[row.kind, default: .zero][reason] += row.patch.area
      }
      for (kind, a) in parts {
        print(v1 ? "ROOM_V1_LEFT" : "ROOM_LEFT", tick, kind, a.x, a.y, a.z, a.w)
      }
    }
  }
}

extension SharpJudge {
  func picture(_ e: Exposure, frame: CameraFrame, n: Int, flying: Bool) {
    if flying { feed?.take(e, n: n) }
    let c = e.camera
    let d = c.rotate([0, 0, -1])
    let luma = Double(frame.luma.reduce(0) { $0 + Int($1) }) / Double(frame.luma.count)
    print(
      "ROOM_IMAGE", frame.time, n, c.position.x, c.position.y, c.position.z, c.rotation.x,
      c.rotation.y, c.rotation.z, c.rotation.w, atan2(d.x, -d.z), asin(d.y), luma, e.glare)
    if !logged {
      logged = true
      for (i, b) in e.world.boxes.enumerated() {
        print("ROOM_OBJECT", i, b.finish, b.low.x, b.low.y, b.low.z, b.high.x, b.high.y, b.high.z)
      }
    }
  }
}

/// The pilot never sees this sheet. Split failures before and after
/// framing at the actual received exposures, using each cell's own range.
private struct FeedSheet {
  struct Pair {
    var first: P?
    var done = false
    mutating func add(_ ray: P) {
      if let first { if (first * ray).sum() <= cos(.pi / 12) { done = true } } else { first = ray }
    }
  }
  struct Row {
    let cell: Footprint.Cell
    var possible = Pair(), clear = Pair(), aimed = Pair(), sharp = Pair()
  }
  var rows: [Row]
  var last: Exposure?
  init(_ mask: ReachScore) {
    rows = mask.floor.buckets.values.joined().filter {
      $0.p.z >= mask.threshold && mask.fine.contains($0.p)
    }.map { Row(cell: $0) }
  }
  mutating func take(_ e: Exposure, n: Int) {
    defer { last = e }
    guard let last, e.time > last.time else { return }
    let dt = e.time - last.time
    let camera = e.camera
    let dot = abs((last.camera.rotation * camera.rotation).sum())
    let rate = 2 * acos(min(1, dot)) / dt
    let a = last.body.rotate([0, 0, -1])
    let b = e.body.rotate([0, 0, -1])
    let angle = atan2(b.x, -b.z) - atan2(a.x, -a.z)
    let yaw = abs(atan2(sin(angle), cos(angle))) / dt
    let x = camera.rotate([1, 0, 0])
    let y = camera.rotate([0, 1, 0])
    let z = camera.rotate([0, 0, -1])
    let lens = SimulatedWorld.lens
    let f = lens.fx * 3840
    var seen = 0
    var blur = 0
    for i in rows.indices {
      let cell = rows[i].cell
      let v = camera.position - cell.p
      let d = v.norm
      guard d >= 0.35, Footprint.gsd(ray: v, normal: cell.n, focal: f) <= 0.0025 else { continue }
      let ray = v / d
      rows[i].possible.add(ray)
      let start = cell.p + cell.n * 0.00001
      guard
        !e.world.boxes.dropFirst().contains(where: {
          $0.intersects(from: start, to: camera.position)
        })
      else { continue }
      rows[i].clear.add(ray)
      let depth = -(z * v).sum()
      guard !e.glare, abs((x * v).sum()) * lens.fx < depth * 0.5,
        abs((y * v).sum()) * lens.fy < depth * 0.5
      else { continue }
      rows[i].aimed.add(ray)
      seen += 1
      if dt <= 0.35 && f / 120 * (rate + e.velocity.norm / d) <= 1 {
        rows[i].sharp.add(ray)
      } else {
        blur += 1
      }
    }
    print("ROOM_FEED", n, e.time, yaw, rate, seen, blur)
  }

  func report() {
    for row in rows {
      let p = row.cell.p
      let stage =
        row.sharp.done
        ? "sharp"
        : row.aimed.done
          ? "blur" : row.clear.done ? "framing" : row.possible.done ? "occluded" : "range-or-angle"
      print("ROOM_TARGET", p.x, p.y, p.z, stage)
    }
  }
}
