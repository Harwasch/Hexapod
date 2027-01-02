import DroneExplore
import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import Sortie

private func target(time: Double, yaw: Double = 0) -> SpinScan.Keyframe {
  let world = SimulatedWorld(home: 1, seed: 2)
  return world.render(
    camera: SimulatedWorld.pose(at: [0, 1, 0], yaw: yaw), width: 96, height: 54, time: time)
}

@Test func reproducibleReadoutAndIndependentSwitches() throws {
  let a = target(time: 0)
  let b = target(time: 0.1, yaw: 0.2)
  func photograph(_ without: String, seed: UInt64 = 2) throws -> (CameraFrame, SensorReading) {
    var sensor = try VirtualCamera(seed: seed, without: without)
    _ = try sensor.expose(a)
    return try sensor.expose(b)
  }
  let (frame, stats) = try photograph("")
  #expect(try photograph("").0 == frame)
  #expect(try photograph("", seed: 3).0 != frame)
  #expect(stats.smearPixels > 0 && stats.skewPixels > 0 && stats.gain != 1 && stats.noise)
  for effect in Effect.allCases {
    let (other, reading) = try photograph(effect.rawValue)
    #expect(other.luma != frame.luma)
    #expect((reading.smearPixels == 0) == (effect == .blur))
    #expect((reading.skewPixels == 0) == (effect == .rolling))
    #expect((reading.gain == 1) == (effect == .exposure))
    #expect(reading.noise == (effect != .noise))
  }
  let neutral = try photograph("noise,exposure,blur,rolling").0
  #expect(neutral.rgb == b.picture.rgb)
}

@Test func cameraRejectsHostileSamples() throws {
  #expect(throws: (any Error).self) { try VirtualCamera(seed: 2, without: "alll") }
  var sensor = try VirtualCamera(seed: 2)
  let key = target(time: 1)
  _ = try sensor.expose(key)
  #expect(throws: (any Error).self) { try sensor.expose(key) }
  for invalid in [Double.nan, .infinity, -1] {
    var image = target(time: 2)
    image.depth.metres[0] = Float(invalid)
    #expect(throws: (any Error).self) { try sensor.expose(image) }
  }
  var bad = target(time: 2)
  bad.picture.rgb = []
  #expect(throws: (any Error).self) { try sensor.expose(bad) }
}

@Test func shutterFollowsLightingAndMotion() throws {
  let x = target(time: 0)
  let y = target(time: 0.1, yaw: 0.1)
  var sensor = try VirtualCamera(seed: 2)
  let still = try sensor.expose(x).1
  let dim = try sensor.expose(y, dim: true).1
  var sunlight = try VirtualCamera(seed: 2)
  _ = try sunlight.expose(x, outdoor: true)
  let bright = try sunlight.expose(y, outdoor: true).1
  #expect(still.smearPixels < 0.001 && still.skewPixels < 0.001)
  #expect(dim.shutterMS > still.shutterMS && still.shutterMS > bright.shutterMS)
  #expect(dim.smearPixels > bright.smearPixels && dim.mean < bright.mean)
}

@Test func prescribedCameraFlightsExerciseTheIntendedRegion() throws {
  for passage in Passage.allCases {
    let site = try passage.site
    let world = site.world
    if passage == .doorway {
      let door = try #require(world.doorway)
      #expect(site.spin().vertices.allSatisfy { Double($0.z) > door.z - 0.12 })
      #expect(passage.view(world, at: 14).position.z < door.z - 2)
    }
    var readings = ScriptClock(world)
    var seen = false
    for n in stride(from: 30, through: 149, by: 5) {
      let s = passage.sample(world, n: n, readings: &readings)
      let frame = world.render(camera: s.camera, width: 96, height: 54, time: s.time)
      if passage.region(world, s, frame) { seen = true }
      #expect(
        world.clearance(at: s.body.position, halfExtents: SimulatedWorld.profile.halfExtents) > 0)
    }
    #expect(seen)
  }
}

@Test func indoorProcessingSuppressesWeakTextureAndRetainsStrongEdges() throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  var image = world.render(camera: world.launch, time: 0)
  let w = image.picture.width
  let n = w * image.picture.height
  var pixels = [UInt8]()
  for i in 0..<n {
    let value: UInt8 = i % w < w / 2 ? (i % 2 == 0 ? 110 : 114) : 180
    pixels.append(contentsOf: [value, value, value])
  }
  image.picture.rgb = pixels
  var indoor = try VirtualCamera(seed: 2, without: "noise")
  var outdoor = indoor
  let a = try indoor.expose(image).0
  let b = try outdoor.expose(image, outdoor: true).0
  #expect(b.rgb == pixels)
  #expect(a.luma[80] == a.luma[81])
  #expect(a.luma[w - 80] > b.luma[w - 80])
  #expect(a.luma[80] == a.rgb?[3 * 80])
}

@Test func indoorHistoryRejectsMotionGapsAndNewObjects() {
  func second(_ motion: Double, _ dt: Double, _ level: UInt8 = 120) -> UInt8 {
    var filter = IndoorHistory()
    var rgb = [UInt8](repeating: 100, count: 3)
    var gray: [UInt8] = [100]
    filter.update(rgb: &rgb, gray: &gray, motion: 0, dt: 0.1)
    rgb = [level, level, level]
    gray = [level]
    filter.update(rgb: &rgb, gray: &gray, motion: motion, dt: dt)
    #expect(rgb == [gray[0], gray[0], gray[0]])
    return gray[0]
  }
  let still = second(0, 0.1)
  #expect(100 < still && still < 120)
  #expect(second(0.1, 0.1) > still)
  #expect(second(0.25, 0.1) == 120)
  #expect(second(0, 0.2) == 120)
  #expect(second(0, 0.1, 200) == 200)
}

@Test func translationUsesDepthAndRowsRunTopToBottom() throws {
  let a = target(time: 0)
  var b = target(time: 0.1)
  let w = b.picture.width
  let h = b.picture.height
  b.depth.camera.position.x += 0.5
  b.picture.rgb = (0..<(w * h * 3)).map { UInt8(2 * (($0 / 3) % w)) }
  func atDepth(_ depth: Float) throws -> (CameraFrame, SensorReading) {
    var sensor = try VirtualCamera(seed: 1, without: "blur,exposure,noise")
    _ = try sensor.expose(a)
    var plane = b
    plane.depth.metres = Array(repeating: depth, count: w * h)
    return try sensor.expose(plane)
  }
  let (frame, near) = try atDepth(2)
  let far = try atDepth(4).1
  let sky = try atDepth(0).1
  let top = w / 2
  let bottom = (h - 1) * w + top
  #expect(frame.luma[top] < UInt8(w))
  #expect(frame.luma[bottom] > UInt8(w))
  #expect(abs(near.skewPixels - 2 * far.skewPixels) < 0.0001)
  #expect(sky.skewPixels < 0.0001)
}

@Test func blockedLaunchProbeSeparatesShaftFromVisualMotion() async throws {
  let site = try Site("home")
  let scan = site.spin()
  let explorer = DroneExplorer()
  let profile = SimulatedWorld.profile
  try await explorer.begin(scan: scan, space: site.world.space, profile: profile, resume: nil)
  let map = await explorer.freeSpace()
  let pose = PoseEstimate(
    time: 1, state: .locked, body: scan.launch,
    velocity: [0, -0.01, 0], error: 0.02, confidence: 1)
  let probe = try #require(LaunchProbe(map: map, pose: pose, age: 0.1, profile: profile))
  #expect(probe.unexpanded == probe.rise)
  #expect(probe.brakeDistance > 0 && probe.brakeTravel == 0)
  #expect(LaunchProbe(map: map, pose: pose, age: 0.51, profile: profile) == nil)
}
