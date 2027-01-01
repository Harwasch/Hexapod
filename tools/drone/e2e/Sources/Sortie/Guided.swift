#if SORTIE_GUIDED
  import Foundation
  import DroneKit
  @testable import DroneExplore
  @testable import DroneSimulated

  /// Fixture construction ends before the phone scan. The controller receives only stops.
  /// Keep the clean nominal path for measuring the challenge, never for navigation.
  struct RouteFixture {
    struct Object: Encodable {
      let name: String
      let low, high: P
      let segment: Int
    }
    struct Record: Encodable {
      let mode: String
      let seed: UInt64
      let stops: [Pose]
      let path: [P]
      let objects: [Object]
    }
    let record: Record
    let stops: [Tour.Stop]

    init(_ site: Site, mode: String) throws {
      let world = site.world
      guard ["clean", "dark", "wall"].contains(mode), site.lot.name == "Home",
        let area = site.lot.confirmedByPersonPress(shown: site.lot, at: 0)
      else { throw DroneFailure.refused("Expected a home route fixture") }
      let mission = Mission(
        scan: [area], mayFly: [area], launches: [world.launch.position],
        heightLimit: world.space.ceiling)
      let tour = Tour(world, mission: mission, plan: Footprint(world), surface: Surface(world))
      stops = tour.views
      var path = [tour.home]
      for goal in stops.map(\.p) + [tour.home] {
        guard let leg = tour.route(path.last!, goal) else {
          throw DroneFailure.refused("Missing clean nominal leg")
        }
        path += leg
      }
      let objects = mode == "clean" ? [] : try Self.place(path, world)
      record = Record(
        mode: mode, seed: world.seed, stops: stops.map(\.camera), path: path, objects: objects)
    }

    func install(in world: inout SimulatedWorld) {
      let tint = record.mode == "wall" ? 0xe9dfce : 0x392d23
      for o in record.objects { world.boxes.append(SimBox(o.low, o.high, .blank, tint)) }
    }

    // Require a near miss on the actual nominal polyline. No hard-coded room coordinates.
    // Prefer early encounters within each object's height band. Randomize side and offset.
    static func place(_ path: [P], _ world: SimulatedWorld) throws -> [Object] {
      var rng = Noise(state: world.seed)
      let hull = SimulatedWorld.profile.halfExtents
      let h = world.space.ceiling
      let launch = world.launch.position
      var added = [Object]()
      let segments = Array(zip(path, path.dropFirst()))
      func placeOne(_ name: String, width: Double, bottom: Double, top: Double) throws {
        for (i, leg) in segments.enumerated() {
          let (a, b) = leg
          if (b - a).norm < 0.1 || max(a.y, b.y) < bottom - hull.y || min(a.y, b.y) > top + hull.y {
            continue
          }
          for _ in 0..<64 {
            let q = a + (b - a) * (0.5 + 0.48 * rng.sample())
            let x = q.x + 0.24 * rng.sample()
            let z = q.z + 0.24 * rng.sample()
            let lo = P(x - width / 2, bottom, z - width / 2)
            let hi = P(x + width / 2, top, z + width / 2)
            let box = SimBox(lo, hi, .blank, 0)
            let centre = (lo + hi) / 2
            let half = (hi - lo) / 2
            // Keep the guard's uncertainty-expanded launch sweep clear too.
            // The original 50 cm column left a cord in the measured lift volume.
            guard
              !box.intersects(
                from: launch, to: launch + P(0, h, 0), halfExtents: P(repeating: 1.4)),
              box.intersects(from: a, to: b, halfExtents: hull + 0.08),
              !segments.contains(where: { box.intersects(from: $0.0, to: $0.1, halfExtents: hull) }
              ),
              !world.boxes.dropFirst().contains(where: {
                $0.low.y < top && $0.high.y > bottom && $0.low.x <= hi.x && $0.high.x >= lo.x
                  && $0.low.z <= hi.z && $0.high.z >= lo.z
              }),
              !added.contains(where: {
                SimBox($0.low, $0.high, .blank, 0).distance(from: centre, halfExtents: half) < 0.35
              })
            else { continue }
            added.append(Object(name: name, low: lo, high: hi, segment: i))
            return
          }
        }
        throw DroneFailure.refused("No route encounter for " + name)
      }
      try placeOne("leg", width: 0.035, bottom: 0, top: 0.74)
      try placeOne("cord", width: 0.02, bottom: 1.91, top: h)
      try placeOne("pole", width: 0.03, bottom: 0, top: h)
      return added
    }
  }

  /// No world, truth pose, precomputed paths, collision oracle or fabricated budget.
  final class Guided {
    let stops: [Tour.Stop]
    private(set) var index = 0, skipped = 0
    private(set) var returning = false
    private var best = Double.infinity, improved = 0.0
    private var held: Double?
    private var lastPicture = -Double.infinity
    private var drift = DriftControl()

    init(_ stops: [Tour.Stop]) { self.stops = stops }

    func wish(
      pose: PoseEstimate, telemetry: Telemetry, now: Double, space: any FreeSpace,
      budget: ReturnBudget, ordinary: FlightWish
    ) -> FlightWish {
      if ordinary.phase == .land || ordinary.phase == .done || ordinary.phase == .goHome {
        returning = true
        return ordinary
      }
      if pose.time - lastPicture > 0.25 { held = nil }
      lastPicture = pose.time
      let hover = FlightWish(phase: .hover)
      guard let map = space as? Volume, pose.usableLock, let body = pose.body,
        let camera = pose.camera,
        let percent = telemetry.batteryPercent, case .seconds(let cost) = budget, cost.isFinite
      else {
        held = nil
        return hover
      }
      let profile = SimulatedWorld.profile
      let home = map.launch + P(0, 1.2, 0)
      let p = body.position
      if index >= stops.count || (percent / 100 - 0.20) * profile.flightSeconds <= cost + 35 {
        returning = true
      }
      guard pose.forApproach(at: now) else {
        held = nil
        return hover
      }
      let stop = returning ? Tour.Stop(p: home, yaw: 0, pitch: -1.4) : stops[index]
      let d = stop.p - p
      if d.norm < best - 0.03 {
        best = d.norm
        improved = now
      }
      if !returning && now - improved > 8 {
        index += 1
        skipped += 1
        held = nil
        best = .infinity
        return hover
      }
      let angle = stop.yaw - body.headingInMap
      let yaw = atan2(sin(angle), cos(angle))
      let pitch = asin(max(-1, min(1, camera.worldRate([0, 0, -1]).y)))
      let turn = max(-1, min(1, 2.25 * yaw))
      var request = FlightWish(phase: .turn, turn: turn, gimbalPitch: stop.pitch)
      if d.norm < 0.065 && (pose.velocity?.norm ?? .infinity) < 0.08 {
        if returning { return FlightWish(phase: .land) }
        if abs(yaw) < 0.045 && abs(pitch - stop.pitch) < 0.03 {
          held = held ?? now
          if now - held! >= 0.30 {
            index += 1
            best = .infinity
            held = nil
          }
        } else {
          held = nil
        }
      } else {
        held = nil
        let speed = min(DriftControl.cruise, 1.7 * d.norm)
        if d.norm > 0 {
          request = FlightWish(
            phase: returning ? .goHome : .explore, velocity: d * (speed / d.norm),
            turn: turn, gimbalPitch: stop.pitch)
        }
      }
      return drift.shape(
        request, position: p, visual: pose.velocity,
        controller: telemetry.velocity.map { DriftControl.worldVelocity($0, body: body) },
        picture: pose.time, telemetry: telemetry.receivedAt, now: now
      ) { v, speed in
        DriftControl.speed(
          direction: v, request: speed, pose: pose, telemetry: telemetry,
          profile: profile, map: map, now: now)
      }
    }
  }
#endif
