import DroneKit
import DroneMission
import Foundation

/// Run on registered preview frames away from the control loop. Sample the
/// measured room boundary before footprint erosion. This produces questions,
/// never free-space votes, waypoints, or pass decisions.
public struct OpeningSurvey: Sendable {
  private struct Look: Sendable {
    let kind: SeenOpening.Kind
    let centre, eye: Point
    let outward: Flat
    let half, time, error: Double
  }
  private var prior: [Look] = []
  private var anchors: [Point] = []
  private var divisions: [Flat: Flat] = [:]
  private var latest = -Double.infinity
  private var another: Look?
  private var lidar: [View] = []
  public init() {}

  /// The phone tracker need not manufacture dense clear ranges. A registered
  /// handheld LiDAR spin can independently witness the same threshold. The
  /// caller must supply the measured registration bound, not assume zero.
  public init(spin: SpinScan, registrationBound: Double) {
    guard (0...0.1).contains(registrationBound) else { return }
    for frame in spin.keyframes.prefix(120) {
      var d = frame.depth
      d.positionBound = max(d.positionBound ?? 0, registrationBound)
      if d.time == frame.picture.time, d.lens == frame.picture.lens,
        let view = View(d, frame.picture)
      {
        lidar.append(view)
      }
    }
  }

  private func witnessed(
    _ centre: Flat, side: Flat, half: Double, floor: Double,
    out: Flat, view: View
  ) -> Bool {
    if lidar.isEmpty { return view.ranges != nil }
    var rays = Set<Int>()
    for scan in lidar {
      guard ((centre - scan.eye.flat) * out).sum() > 0.5 else { continue }
      for x in -1...1 {
        let p = centre + side * (Double(x) * half * 0.6)
        for (i, y) in [0.17, 0.55, 1.0, 1.5].enumerated() {
          guard let hit = scan.sample(p, floor + y, handheld: true) else { continue }
          let margin = scan.error(at: hit.z)
          if abs(hit.measured - hit.z) <= margin + 0.06
            || abs(hit.independent - hit.z) <= margin + 0.06
          {
            return false
          }
          if min(hit.measured, hit.independent) > hit.z + margin + (i == 0 ? 0.06 : 0.35) {
            rays.insert((x + 1) * 4 + i)
          }
        }
      }
    }
    return view.ranges != nil || rays.count == 12
  }

  /// Optional nearby camera station. Use only if it is already cheap on the
  /// current survey. The normal path planner and guard still own the move.
  public func secondLook(
    from eye: SIMD3<Double>, mission: Mission, space: any FreeSpace,
    halfExtents: SIMD3<Double>, spareSeconds: Double, now: Double
  ) -> SIMD3<Double>? {
    guard let a = another, (0...1).contains(now - a.time), (eye - a.eye).length < 0.2,
      spareSeconds.isFinite, spareSeconds > 10, halfExtents.sane, halfExtents.min() >= 0
    else { return nil }
    let box = halfExtents + Point(repeating: 0.25 + a.error)
    for sign in [-1.0, 1.0] {
      let side = Point(-a.outward.y, 0, a.outward.x) * sign
      let next = eye + side * 0.35
      if mission.allows(from: eye, to: next, halfExtents: box),
        space.freeTravel(from: eye, along: side, halfExtents: box, limit: 0.35) >= 0.35,
        space.freeTravel(from: next, along: -side, halfExtents: box, limit: 0.35) >= 0.35
      {
        return next
      }
    }
    return nil
  }

  /// Supply the local surveyed ground Y. For land, the permission edge must
  /// also be a known land division. Ordinary texture changes alone never count.
  public mutating func observe(
    _ depth: DepthView, picture: CameraFrame, mission: Mission,
    floor: Double, kind: SeenOpening.Kind, profile: DroneProfile, now: Double
  ) -> [SeenOpening] {
    guard (0...0.5).contains(now - depth.time), depth.time > latest, depth.time >= 0,
      depth.time == picture.time, picture.lens == depth.lens,
      profile.flightSeconds.isFinite, profile.flightSeconds > 0,
      floor.isFinite, mission.isConfirmed, let view = View(depth, picture),
      view.ranges != nil || !lidar.isEmpty,
      mission.allows(view.eye, halfExtents: .zero)
    else { return [] }
    latest = depth.time
    another = nil
    prior.removeAll { depth.time - $0.time > 6 }
    var result: [SeenOpening] = []
    var remaining = 1600
    for area in mission.mayFly where area.source != .parcel {
      let ring = area.outline
      for i in ring.indices {
        let start = ring[i]
        let delta = ring[(i + 1) % ring.count] - start
        let length = sqrt((delta * delta).sum())
        guard length > 0.6 else { continue }
        let side = delta / length
        var out = Flat(side.y, -side.x)
        let toEdge = start - view.eye.flat
        if (toEdge * out).sum() < 0 { out = -out }
        let range = (toEdge * out).sum()
        guard (1...5).contains(range), (view.forward.flat * out).sum() > 0.55,
          area.error <= 0.12
        else { continue }
        let foot = -(toEdge * side).sum()
        let low = max(0, foot - 4)
        let high = min(length, foot + 4)
        guard high - low >= 0.6 else { continue }
        let count = Int((high - low) / 0.06)
        remaining -= count
        guard remaining >= 0 else { return result }
        let error = max(area.error, view.error(at: range))
        guard error <= 0.12 else { continue }
        func at(_ index: Int) -> Flat { start + side * (low + 0.06 * Double(index)) }
        var first: Int?
        for index in 0...count {
          let point = at(index)
          let clear = view.through(point, floor: floor)
          if clear && first == nil { first = index }
          if clear && index < count { continue }
          guard let left = first else { continue }
          first = nil
          let right = clear ? index : index - 1
          var half = Double(right - left) * 0.03
          guard half >= 0.27 else { continue }
          var mid = (at(left) + at(right)) / 2
          if kind == .land {
            // The crop moves with the camera. Keep one measured two-metre
            // section of a known division fixed between views and visits.
            let key = start + delta / 2
            let fixed = divisions[key] ?? mid
            let offset = fixed - mid
            guard half >= 1 + sqrt((offset * offset).sum()),
              view.division(fixed, ground: floor, out: out, side: side)
            else { continue }
            mid = fixed
            half = 1
          } else {
            guard left >= 2, right + 2 <= count,
              view.post(at(left - 2), floor: floor, kind: kind),
              view.post(at(right + 2), floor: floor, kind: kind)
            else { continue }
          }
          // Oblique rays near the jambs can meet a corridor wall. Only
          // include the central span seen all the way to the far station.
          for step in 0...Int(ceil(half / 0.03)) {
            let x = min(half, Double(step) * 0.03)
            if !view.beyond(mid + side * x, floor: floor)
              || !view.beyond(mid - side * x, floor: floor)
            {
              half = x - 0.03
              break
            }
          }
          guard half >= (kind == .land ? 1 : 0.27) else { continue }
          guard
            !mission.mayFly.contains(where: {
              $0.includes(Point(mid.x, floor + 1, mid.y) + Point(out.x, 0, out.y) * 0.6)
            })
          else { continue }
          guard witnessed(mid, side: side, half: half, floor: floor, out: out, view: view)
          else { continue }
          if kind == .land && divisions.count < 256 { divisions[start + delta / 2] = mid }
          let centre = Point(mid.x, floor + 1, mid.y)
          let look = Look(
            kind: kind, centre: centre, eye: view.eye, outward: out,
            half: half, time: latest, error: error)
          let match = prior.first { a in
            a.kind == kind && (a.centre - centre).length < 0.13
              && (a.outward * out).sum() > 0.98 && abs(a.half - half) < 0.13
              && abs(((view.eye - a.eye).flat * side).sum()) > 0.2 + a.error + error
          }
          if prior.count >= 64 { prior.removeFirst() }
          prior.append(look)
          guard let match else {
            another = look
            continue
          }
          let span = min(half, match.half) - (match.centre - centre).length
          guard span >= 0.23 else { continue }
          let key: Int
          if let known = anchors.firstIndex(where: { ($0 - centre).length < 0.5 }) {
            key = known
          } else {
            guard anchors.count < 256 else { continue }
            key = anchors.count
            anchors.append(centre)
          }
          // A bounded initial target on the far side, back into the current
          // room for overlap. Never silently grow it to the rest of the floor.
          let near = mid - out * min(1.6, range)
          let far = mid + out * 1.2
          let uncertainty = max(error, match.error) + 0.03
          // Keep the preview inside the current vertical band, including
          // both error bounds. A threshold never offers a different floor.
          let margin = area.error + uncertainty + 0.01
          let bottom = max(floor, (area.floor ?? -.infinity) + margin)
          let top = min(
            floor + 2.1, mission.heightLimit - uncertainty, (area.ceiling ?? .infinity) - margin)
          guard bottom < centre.y, centre.y < top else { continue }
          let names = kind == .door ? "Room" : "Area"
          let target = AreaProposal(
            id: "opening-\(key+1)", name: "\(names) \(key+2)", source: .found,
            outline: [
              near - side * span, near + side * span, far + side * span, far - side * span,
            ],
            error: uncertainty, floor: bottom, ceiling: top)
          // Price the visible new ground and the trip. The overlapping
          // strip inside the current room is already in the scan budget.
          let travel = Cost.percent(2 * ((centre - view.eye).length + 1.2) / 0.22, profile)
          let work = Cost.percent(Cost.closeUp * 2 * span * 1.2, profile)
          let found = FoundArea(
            area: target, kind: kind == .door ? .doorway : kind == .gate ? .gate : .ground,
            coverage: 0, batteryPercent: min(100, work + travel), travelPercent: travel)
          if let opening = SeenOpening(
            kind: kind, centre: centre, outward: out, target: found, picture: picture)
          {
            result.append(opening)
          }
        }
      }
    }
    return result
  }

  private struct View {
    let depth: DepthView
    let photo: CameraFrame
    let ranges: ClearRanges?
    let eye, forward, right, down: Point
    let bound: Double
    init?(_ d: DepthView, _ picture: CameraFrame) {
      guard (32...4096).contains(d.width), (24...4096).contains(d.height),
        (32...8192).contains(picture.width), (24...8192).contains(picture.height),
        picture.width * picture.height == picture.luma.count,
        d.width * d.height == d.metres.count, d.lens.calibrated, d.camera.sane,
        (0.1...10).contains(d.lens.fx), (0.1...10).contains(d.lens.fy),
        (0...1).contains(d.lens.cx), (0...1).contains(d.lens.cy),
        (0...0.05).contains(d.relativeError), let bound = d.positionBound, (0...0.1).contains(bound)
      else { return nil }
      self.bound = bound
      if let ranges = d.clearRanges {
        guard ranges.metres.count == d.metres.count, ranges.confidence.count == d.metres.count
        else { return nil }
      }
      self.ranges = d.clearRanges
      depth = d
      photo = picture
      eye = d.camera.position
      forward = d.camera.rotate([0, 0, -1])
      right = d.camera.rotate([1, 0, 0])
      down = d.camera.rotate([0, -1, 0])
    }

    func error(at distance: Double) -> Double { bound + 2 * distance * depth.relativeError }

    struct Hit {
      let z, measured, independent, y: Double
      let luma: Int
    }

    func sample(_ p: Flat, _ height: Double, handheld: Bool = false) -> Hit? {
      let v = Point(p.x, height, p.y) - eye
      let z = (v * forward).sum()
      guard z > 0.1 else { return nil }
      let lens = depth.lens
      let x = lens.cx + lens.fx * (v * right).sum() / z
      let y = lens.cy + lens.fy * (v * down).sum() / z
      guard (0.02...0.98).contains(x), (0.02...0.98).contains(y) else { return nil }
      let col = Int(x * Double(depth.width))
      let row = Int(y * Double(depth.height))
      let k = row * depth.width + col
      var d = Double(depth.metres[k])
      var clear = d
      if let ranges {
        let c = ranges.confidence[k]
        let r = Double(ranges.metres[k])
        clear = (0.85...1).contains(c) && (0.1...30).contains(r) ? r : 0
        // The spin carries *complementary* ranges beyond LiDAR reach.
        // Either positive measurement can corroborate the two live views.
        // Keep both when present so a nearer obstruction always vetoes.
        if handheld {
          if d == 0 { d = clear }
          if r == 0 && (0.85...1).contains(c) { clear = d }
        }
      }
      guard (0.1...30).contains(d) else { return nil }
      let photoIndex = Int(y * Double(photo.height)) * photo.width + Int(x * Double(photo.width))
      let u = ((Double(col) + 0.5) / Double(depth.width) - lens.cx) / lens.fx
      let w = ((Double(row) + 0.5) / Double(depth.height) - lens.cy) / lens.fy
      let end = eye.y + d * (forward.y + right.y * u + down.y * w)
      return Hit(z: z, measured: d, independent: clear, y: end, luma: Int(photo.luma[photoIndex]))
    }

    func through(_ p: Flat, floor: Double) -> Bool {
      // Positive independent clearance and actual depth, including below a
      // window sill. A missing or reflected depth hit alone cannot qualify.
      for i in 0...8 {
        let h = 0.12 + Double(i) * 0.2
        guard let hit = sample(p, floor + h) else { return false }
        let margin = error(at: hit.z) + (i == 0 ? 0.035 : i == 1 ? 0.18 : 0.48)
        guard min(hit.measured, hit.independent) > hit.z + margin,
          i != 0 || abs(hit.y - floor) < 0.09
        else { return false }
      }
      return true
    }

    func beyond(_ p: Flat, floor: Double) -> Bool {
      guard let beyond = sample(p, floor + 1.05),
        min(beyond.independent, beyond.measured) > beyond.z + 1.2 + error(at: beyond.z)
      else { return false }
      return true
    }

    func post(_ p: Flat, floor: Double, kind: SeenOpening.Kind) -> Bool {
      for y in [0.18, 0.65, kind == .gate ? 1.0 : 1.65] {
        guard let hit = sample(p, floor + y), abs(hit.measured - hit.z) <= 0.12 else {
          return false
        }
      }
      return true
    }

    func division(_ p: Flat, ground: Double, out: Flat, side: Flat) -> Bool {
      var sign = 0
      for x in [-0.6, 0, 0.6] {
        let q = p + side * x
        guard let a = sample(q - out * 0.3, ground), let b = sample(q + out * 0.3, ground),
          abs(a.y - ground) < 0.10, abs(b.y - ground) < 0.10, abs(a.luma - b.luma) > 36,
          sign == 0 || sign == (a.luma - b.luma).signum()
        else { return false }
        sign = (a.luma - b.luma).signum()
      }
      return true
    }
  }
}

extension Passage {
  /// Match a refused approach only to the one added outline containing the
  /// threshold and the far station. Two adjacent rooms must not alias.
  func addition(in mission: Mission?) -> Area? {
    guard let mission, mission.isConfirmed else { return nil }
    let matches = mission.mayFly.filter {
      $0.source == .found && $0.includes(centre) && $0.includes(centre + forward * 0.64)
    }
    return matches.count == 1 ? matches.first : nil
  }

  /// A space closed at its doorways opens only where a confirmed addition lies behind one. The way
  /// home goes back through that same doorway.
  func isOpen(in map: Volume, _ mission: Mission?, goingHome: Bool) -> Bool {
    map.space.throughDoorways || addition(in: mission) != nil
      || (goingHome && Passage(centre: centre, forward: -forward).addition(in: mission) != nil)
  }
}
