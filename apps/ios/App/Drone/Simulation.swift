import DroneExplore
import DroneKit
import DroneMission
import DroneSimulated
import Foundation
import LiveSplat

/// A drone that isn't there, flown by everything that is: the explorer picks the way, the guard judges
/// every move and the mission asks the person. Only the air, the camera and the battery are made up.
///
/// It is also told where it is and how far away things are. Reading that from pictures is not good
/// enough yet, and a flight that gives up after seconds would show nobody what scanning is like.
actor SimulatedFlight: Drone, DroneDecoder, DroneTracking {
  nonisolated let profile: DroneProfile
  nonisolated let world: SimulatedWorld
  private let drone: SimulatedDrone
  /// The last pictures, oldest first. One may still wait for its turn when the next comes in.
  private var moments = [Exposure]()
  private var depth: DepthView?

  init(_ world: SimulatedWorld) {
    self.world = world
    // The rooms are still: windows shut and fans off, as the app asks for before a real flight.
    var still = SimulatedWorld.profile
    still.wind = 0.12
    profile = still
    drone = SimulatedDrone(world: world, clock: .realTime, readings: .perfect, profile: still)
  }

  // MARK: The drone

  /// Every picture goes the same way as a real one. Its packet holds only a mark, for nothing has to
  /// be decoded.
  func connect() async -> AsyncStream<DroneEvent> {
    let events = await drone.connect()
    let pictures = await drone.watch()
    let (stream, output) = AsyncStream<DroneEvent>.makeStream(bufferingPolicy: .bufferingNewest(64))
    let task = Task {
      await withTaskGroup(of: Void.self) { group in
        group.addTask { for await event in events { output.yield(event) } }
        group.addTask { [weak self] in
          for await moment in pictures {
            await self?.take(moment)
            output.yield(
              .video(
                VideoUnit(codec: .hevc, receivedAt: moment.time, keyframe: true, annexB: Data([1]))))
          }
        }
      }
      output.finish()
    }
    output.onTermination = { _ in task.cancel() }
    return stream
  }
  private func take(_ value: Exposure) { moments = moments.suffix(7) + [value] }
  private func moment(at time: Double) -> Exposure? { moments.last { $0.time == time } }

  func disconnect() async throws { try await drone.disconnect() }
  func takeOff() async throws { try await drone.takeOff() }
  func land() async throws { try await drone.land() }
  func forceLand() async throws { try await drone.forceLand() }
  func setSticks(_ sticks: Sticks) async { await drone.setSticks(sticks) }
  func setGimbal(pitch: Double) async throws { try await drone.setGimbal(pitch: pitch) }
  func setRecording(_ on: Bool) async throws { try await drone.setRecording(on) }

  // MARK: Its camera

  func decode(_ unit: VideoUnit, lens: Lens) -> DecodedPicture? {
    guard let moment = moment(at: unit.receivedAt) else { return nil }
    return DecodedPicture(time: moment.time) { moment.picture().picture }
  }

  // MARK: Where it is

  func begin(scan: SpinScan, profile: DroneProfile) {}

  func track(_ frame: CameraFrame, telemetry: Telemetry?) -> PoseEstimate {
    guard let moment = moment(at: frame.time) else {
      depth = nil
      return PoseEstimate(time: frame.time, state: .lost)
    }
    var view = moment.world.depth(
      camera: moment.camera, width: 160, height: 90, time: moment.time)
    view.relativeError = 0.01
    view.positionBound = 0.03
    // The place is known without looking for anything to recognise.
    view.texture = 1
    depth = view
    return PoseEstimate(
      time: moment.time, state: .locked, body: moment.body, camera: moment.camera,
      velocity: moment.velocity, error: 0.01, confidence: 1, velocityError: 0.02)
  }

  func takeDepth() -> DepthView? {
    defer { depth = nil }
    return depth
  }
}

/// The made-up place, with the quick look around by phone that comes before every flight.
struct SimulatedPlace: Sendable {
  let world: SimulatedWorld
  /// The same home as the person sees it.
  var seen: SimulatedWorld {
    var world = world
    world.calm = true
    return world
  }
  let room: SpinRoom
  /// As if the person had put it down: on the floor the look around found.
  let launch: Pose

  init(_ world: SimulatedWorld) throws {
    self.world = world
    var scan = world.spinScan(extended: true)
    // The person puts the drone down with the phone in hand, which shows the air over that spot.
    for i in 0...5 {
      let time = Double(scan.keyframes.count) / 2
      let hand = world.launch.position + World(0.008, 1.205 - 0.24 * Double(i), 0.008)
      var frame = world.render(camera: SimulatedWorld.pose(at: hand, yaw: 0), time: time)
      frame.depth = world.depth(
        camera: frame.depth.camera, lens: frame.depth.lens, width: 96, height: 54, time: time)
      frame.depth.relativeError = 0.012
      frame.depth.positionBound = 0.012
      scan.keyframes.append(frame)
    }
    // The phone's own mesh of the room around it, without the furniture. A doorway ends the room.
    let low = World(world.space.outline[0].x, world.space.floor, world.doorway?.z ?? world.space.outline[0].y)
    let high = World(world.space.outline[2].x, world.space.ceiling, world.space.outline[2].y)
    room = try SpinRoom(
      mesh: .walls(from: low, to: high), centre: World(0, low.y + 1.25, 0), frames: scan.keyframes)
    var pad = world.launch
    pad.position.y = room.floor + SimulatedWorld.profile.halfExtents.y
    launch = pad
  }

  func mission(
    flow: DroneFlow, preview: (any DronePreview)? = nil,
    guardFactory: @Sendable (any Drone, MissionControls?) -> any MissionGuard = {
      FlightGuard.app(drone: $0, controls: $1)
    }
  ) -> DroneMission {
    let flight = SimulatedFlight(seen)
    let explorer = DroneExplorer(tour: true, still: true)
    return DroneMission(
      aircraft: flight, tracking: flight, explorer: explorer, decoder: flight, preview: preview,
      flow: flow, ceiling: room.flightCeiling, map: { await explorer.missionMap() },
      doors: SpinDoors(room, registrationError: 0), guardFactory: guardFactory)
  }
}

/// Everything a simulated flight needs before its screen opens.
struct Rehearsal: Sendable {
  let place: SimulatedPlace
  /// What the look around by phone already shows.
  let cloud: DroneCloud

  init(home: Int) throws {
    var world = SimulatedWorld(home: home)
    world.furnish()
    try self.init(world)
  }

  init(_ world: SimulatedWorld) throws {
    place = try SimulatedPlace(world)
    var cloud = DroneCloud()
    let seen = place.seen
    for frame in place.room.frames {
      let view = frame.depth
      let picture = seen.render(
        camera: view.camera, lens: view.lens, width: frame.picture.width,
        height: frame.picture.height, time: view.time)
      cloud.add(view, frame: picture.picture, before: true)
    }
    self.cloud = cloud
  }
  /// The phone was just here: found, connected, and waiting for a drone.
  var flow: DroneFlow {
    var flow = DroneFlow()
    flow.start()
    flow.mapped()
    return flow
  }
}

extension ScanMesh {
  /// The six sides of a room, seen from inside.
  fileprivate static func walls(from low: World, to high: World) -> ScanMesh {
    var mesh = ScanMesh()
    for axis in 0..<3 {
      for end in [low, high] {
        let corners = [(false, false), (true, false), (true, true), (false, true)].map { u, v in
          var p = end
          p[(axis + 1) % 3] = (u ? high : low)[(axis + 1) % 3]
          p[(axis + 2) % 3] = (v ? high : low)[(axis + 2) % 3]
          return SIMD3<Float>(p)
        }
        let inward = end == low
        mesh.append(
          ScanMesh(
            vertices: corners,
            faces: [SIMD3(0, 1, 2), SIMD3(0, 2, 3)].map {
              Face(inward ? $0 : SIMD3($0.x, $0.z, $0.y), classification: 0)
            }))
      }
    }
    return mesh
  }
}
