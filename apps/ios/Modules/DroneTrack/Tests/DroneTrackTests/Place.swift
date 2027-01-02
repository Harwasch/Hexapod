import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

// Start on the scanned launch spot, climb to eye level and sway there.
private struct Hover {
  let world: SimulatedWorld
  var n = 0
  var seed: UInt64 = 9
  var truth = [Double: Pose]()

  init(_ tracker: isolated DroneTracker, twin: Bool = false, simulated: Bool = true) throws {
    world = SimulatedWorld(home: 1, seed: 3)
    var scan = ninthSpin(world)
    if twin {
      // The same room again next door.
      scan.keyframes += scan.keyframes.map {
        var key = $0
        key.depth.camera.position.x += 30
        return key
      }
    }
    var profile = SimulatedWorld.profile
    if !simulated {
      profile = DroneProfile(
        model: "Bench", simulated: false, halfExtents: profile.halfExtents, lens: profile.lens,
        gimbalRange: profile.gimbalRange, fullStick: nil, flightSeconds: 300)
    }
    try tracker.begin(scan: scan, profile: profile)
  }

  // One picture, 0.1 s after the last. A frozen picture shows the place where
  // it stopped, under fresh noise.
  mutating func next(
    _ tracker: isolated DroneTracker, dark: Bool = false, silent: Bool = false, frozen: Double? = nil
  ) -> PoseEstimate {
    let t = Double(n) / 10
    func height(_ t: Double) -> Double { max(0, min(1.25, 0.6 * (t - 0.5))) }
    func place(_ t: Double) -> SIMD3<Double> {
      let sway = height(t) < 1.25 ? 0 : 0.01
      return world.launch.position + [sway * sin(2 * t), height(t), sway * cos(1.3 * t)]
    }
    let camera = SimulatedWorld.pose(at: place(frozen ?? t), yaw: 0)
    var picture = world.render(camera: camera, time: t, rgb: false).picture
    if dark { picture.luma = .init(repeating: 8, count: picture.luma.count) }
    picture = Noise.add(picture, &seed)
    let up = t > 0.5
    let v = ((place(t) - place(t - 0.05)) * 200).rounded(.toNearestOrEven) / 10
    let packet = Telemetry(
      receivedAt: t - 0.02, flight: up ? .flying : .grounded, motorsOn: up,
      height: (height(t) * 10).rounded() / 10, velocity: v, attitude: .zero, gimbalPitch: 0,
      sourceOrder: UInt64(n + 1))
    truth[t] = camera
    n += 1
    return tracker.track(picture, telemetry: silent ? nil : packet)
  }
}

@Test func aHoverOffersProofsOfItsPlace() async throws {
  try await offers(DroneTracker(), simulated: true)
  try await offers(DroneTracker(), simulated: false)
}

private func offers(_ tracker: isolated DroneTracker, simulated: Bool) throws {
  var flight = try Hover(tracker, simulated: simulated)
  var marks = Set<UInt64>()
  var locks = 0
  for _ in 0..<80 {
    let result = flight.next(tracker)
    if result.usableLock { locks += 1 }
    guard let place = result.place else { continue }
    #expect(result.usableLock && place.pictureTime < result.time)
    #expect(result.time - place.pictureTime <= 3)
    guard marks.insert(place.pictureID).inserted else { continue }
    let camera = try #require(flight.truth[place.pictureTime])
    let d = place.position - camera.position
    #expect(hypot(d.x, d.z) <= place.horizontalLimit, "at \(place.pictureTime)")
    #expect(abs(d.y) <= place.verticalLimit, "at \(place.pictureTime)")
    #expect(max(place.horizontalLimit, place.verticalLimit) < 0.15)
    #expect(abs(place.yaw) < 0.03 && abs(place.pitch) < 0.03)
  }
  #expect(locks > 70)
  // Nobody has tested the search on a real aircraft.
  if simulated { #expect(marks.count >= 3) } else { #expect(marks.isEmpty) }
}

// The tracker knows which of two equal rooms it took off in. One picture
// cannot know it.
@Test func twinRoomsGiveNoProof() async throws {
  try await twins(DroneTracker())
}

private func twins(_ tracker: isolated DroneTracker) throws {
  var flight = try Hover(tracker, twin: true)
  var locks = 0
  for _ in 0..<80 {
    let result = flight.next(tracker)
    if result.usableLock { locks += 1 }
    #expect(result.place == nil)
  }
  #expect(locks > 40)
}

@Test func aFrozenViewProvesNothingNew() async throws {
  try await freeze(DroneTracker())
}

private func freeze(_ tracker: isolated DroneTracker) throws {
  var flight = try Hover(tracker)
  var last = -1.0
  for _ in 0..<60 { last = max(last, flight.next(tracker).place?.pictureTime ?? -1) }
  #expect(last > 3)
  let stop = Double(flight.n) / 10
  for _ in 0..<30 {
    if let place = flight.next(tracker, frozen: stop).place {
      #expect(place.pictureTime <= stop)
    }
  }
}

// A position that a search of the scan brought back cannot be confirmed by
// the same search. The launch spot would do.
@Test func aSearchCannotConfirmItself() async throws {
  try await again(DroneTracker())
}

private func again(_ tracker: isolated DroneTracker) throws {
  var flight = try Hover(tracker)
  var before = 0
  for _ in 0..<60 where flight.next(tracker).place != nil { before += 1 }
  #expect(before > 10)
  for _ in 0..<20 { #expect(flight.next(tracker, dark: true, silent: true).place == nil) }
  var locks = 0
  for _ in 0..<80 {
    let result = flight.next(tracker)
    if result.usableLock { locks += 1 }
    #expect(result.place == nil)
  }
  #expect(locks > 20)
}

// Packets that say "at rest" bridge a short darkness. For two seconds they
// could hide a drift of a quarter of a metre on top of their own delay, and
// the search that ends such a gap cannot confirm itself.
@Test func aLongDarknessNeedsTheLaunchSpotAgain() async throws {
  try await darken(DroneTracker(), pictures: 5, offers: true)
  try await darken(DroneTracker(), pictures: 20, offers: false)
}

private func darken(_ tracker: isolated DroneTracker, pictures: Int, offers: Bool) throws {
  var flight = try Hover(tracker)
  for _ in 0..<60 { _ = flight.next(tracker) }
  for _ in 0..<pictures { #expect(!flight.next(tracker, dark: true).usableLock) }
  var locks = 0
  var places = 0
  let back = Double(flight.n) / 10
  for _ in 0..<60 {
    let result = flight.next(tracker)
    if result.usableLock { locks += 1 }
    if let place = result.place, place.pictureTime >= back { places += 1 }
  }
  #expect(locks > 20, "\(pictures) dark pictures")
  #expect((places > 0) == offers, "\(pictures) dark pictures")
}
