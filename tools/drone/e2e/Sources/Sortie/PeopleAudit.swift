#if SORTIE_PEOPLE
import DroneKit
import DroneSimulated
import Foundation

@testable import DroneExplore

/// Truth stays here. No map votes, tracker calls or guard inputs.
final class PeopleAudit {
  struct View: Encodable {
    let time, gap: Double
    let pixels: Int
  }

  struct Record: Encodable {
    var firstVisible, firstAirborne, firstDelivered: View?
    var spinVertices = 0, phonePoints = 0, flightPoints = 0
    var spinSolidAtStart = 0, spinSolidAtEnd = 0
    var solidAtEnd = 0, vacatedSolidAtEnd = 0
    var seatPreviouslyFree: Int?
    var seatReached = false
    var freeWhileOccupied = [String: Double]()
    var longestFree = 0.0
    var secondsWithFreeCells = 0.0
  }

  struct Report: Encodable {
    let scenario: People.Scenario
    let seed: UInt64
    let paths: [People.Path]
    let measurements: [People.Encounter]
    let subjects: [Record]
    let checks: Int
    let alarms: [Double]
  }

  private struct Cells {
    var mesh = Set<Key>()
    var returns = Set<Key>()
    var previous = Set<Key>()
    var openSince = [Key: Double]()
    var duration = [Key: Double]()
    var seat = Set<Key>()
    var proved = Set<Key>()
  }

  private var records: [Record]
  private var cells: [Cells]
  private var checks = 0, alarms = [Double]()
  private var last: Double?
  private var finalMap: Volume?

  init?(_ world: SimulatedWorld) {
    guard let people = world.people else { return nil }
    records = people.paths.map { _ in Record() }
    cells = people.paths.map { _ in Cells() }
    for (i, path) in people.paths.enumerated() where path.kind == .sitDown {
      cells[i].seat = Self.keys(path.body(path.arrival + 2))
    }
  }

  private static func keys(_ body: People.Body) -> Set<Key> {
    var keys = Set<Key>()
    for part in body.parts {
      let lo = Key(part.low), hi = Key(part.high - 1e-9)
      for x in lo.x...hi.x {
        for y in lo.y...hi.y {
          for z in lo.z...hi.z { keys.insert(Key(x, y, z)) }
        }
      }
    }
    return keys
  }

  func picture(_ e: Exposure, frame: CameraFrame, airborne: Bool, delivered: Bool) {
    guard let people = e.world.people, records.contains(where: {
      $0.firstAirborne == nil || $0.firstDelivered == nil
    }) else { return }
    let pixels = e.world.bodyPixels(camera: e.camera, width: frame.width, height: frame.height)
    for i in records.indices {
      let count = pixels.count { $0 == i }
      guard count > 0 else { continue }
      let gap = people.bodies[i].parts.map {
        $0.distance(from: e.body.position, halfExtents: SimulatedWorld.profile.halfExtents)
      }.min()!
      let view = View(time: e.time, gap: gap, pixels: count)
      if records[i].firstVisible == nil { records[i].firstVisible = view }
      if airborne && records[i].firstAirborne == nil { records[i].firstAirborne = view }
      if delivered && records[i].firstDelivered == nil { records[i].firstDelivered = view }
    }
  }

  func phone(_ scan: SpinScan, world: SimulatedWorld, space: any FreeSpace) throws {
    guard !records.isEmpty else { return }
    var vertices = scan.vertices[...]
    for key in scan.keyframes {
      let d = key.depth
      // Undo the staged Spin.swift registration bias for pixel ownership
      // only. Bin each point at the actual, biased position given to G.
      let bias = world.phonePose(SimulatedWorld.pose(at: .zero, yaw: 0), time: d.time)
      let q = d.camera.rotation
      let turn = SIMD4(q.z, q.w, -q.x, -q.y)
      let pose = Pose(position: d.camera.position - bias.position,
        rotation: q * bias.rotation.w - turn * bias.rotation.y)
      points(d, world: world, truth: pose, vertices: &vertices, phone: true)
    }
    guard vertices.isEmpty, let map = space as? Volume else {
      throw DroneFailure.refused("Cannot match spin vertices to map")
    }
    for i in records.indices {
      records[i].spinSolidAtStart = cells[i].mesh.count { map.state($0) == .solid }
    }
  }

  private func points(_ d: DepthView, world: SimulatedWorld, truth: Pose,
    vertices: inout ArraySlice<SIMD3<Float>>, phone: Bool)
  {
    let ids = world.bodyPixels(camera: truth, width: d.width, height: d.height)
    for j in ids.indices where d.metres[j] > 0 {
      // Only the spin appends vertices, in scan/raster order. Lowering
      // and advice frames contribute depth but no mesh vertices.
      let vertex = vertices.popFirst()
      let i = ids[j]
      guard i >= 0, d.metres[j] <= 12 else { continue }
      let u = ((Double(j % d.width) + 0.5) / Double(d.width) - d.lens.cx) / d.lens.fx
      let v = ((Double(j / d.width) + 0.5) / Double(d.height) - d.lens.cy) / d.lens.fy
      let point = d.camera.position + d.camera.rotate(P(u, -v, -1)) * Double(d.metres[j])
      cells[i].returns.insert(Key(point))
      if let vertex {
        cells[i].mesh.insert(Key(P(vertex)))
        records[i].spinVertices += 1
      }
      if phone { records[i].phonePoints += 1 } else { records[i].flightPoints += 1 }
    }
  }

  func tick(_ state: SimulationState, space: any FreeSpace, exposure: Exposure?,
    depth: DepthView?, detected: Bool?) throws
  {
    guard let map = space as? Volume, let people = state.truth.world.people else {
      throw DroneFailure.refused("Missing people audit volume")
    }
    if let detected {
      checks += 1
      if detected { alarms.append(state.now) }
    }
    finalMap = map
    if let d = depth, let e = exposure, map.observation == d.time, !records.isEmpty {
      var vertices = ArraySlice<SIMD3<Float>>()
      points(d, world: e.world, truth: e.camera, vertices: &vertices, phone: false)
    }
    let now = state.now
    let dt = now - (last ?? now)
    last = now
    for i in records.indices {
      let occupied = Self.keys(people.bodies[i])
      let free = occupied.filter { map.open($0, lifting: false) }
      if !cells[i].previous.isEmpty { records[i].secondsWithFreeCells += dt }
      for k in cells[i].previous {
        cells[i].duration[k, default: 0] += dt
        let duration = now - cells[i].openSince[k]!
        records[i].longestFree = max(records[i].longestFree, duration)
        if !free.contains(k) { cells[i].openSince.removeValue(forKey: k) }
      }
      for k in free.subtracting(cells[i].previous) { cells[i].openSince[k] = now }
      cells[i].previous = free
      let path = people.paths[i]
      if path.kind == .sitDown {
        if let lift = people.launch, now >= lift + path.arrival + 1.5 {
          records[i].seatReached = true
          records[i].seatPreviouslyFree = cells[i].proved.count
        } else if people.launch == nil || now < people.launch! + path.onset {
          for k in cells[i].seat where !occupied.contains(k) && map.open(k, lifting: false) {
            cells[i].proved.insert(k)
          }
        }
      }
    }
  }

  func report(_ people: People) throws -> Report {
    guard let map = finalMap else { throw DroneFailure.refused("Missing final map") }
    for i in records.indices {
      let mesh = cells[i].mesh.filter { map.state($0) == .solid }
      records[i].spinSolidAtEnd = mesh.count
      let solid = cells[i].returns.union(mesh).filter { map.state($0) == .solid }
      records[i].solidAtEnd = solid.count
      records[i].vacatedSolidAtEnd = solid.subtracting(Self.keys(people.bodies[i])).count
      for (k, duration) in cells[i].duration {
        records[i].freeWhileOccupied["\(k.x),\(k.y),\(k.z)"] = duration
      }
    }
    return Report(scenario: people.scenario, seed: people.seed, paths: people.paths,
      measurements: people.measurements, subjects: records, checks: checks, alarms: alarms)
  }
}
#endif
