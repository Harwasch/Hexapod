import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// A hover on points of our own making, with the phone's only view behind.
// Something walks past, or the walls repeat, or a draught hides from the
// readings. Limits may grow until the place is lost, and never be too small.
struct Adrift: Sendable {
  enum Feed { case zero, offset, steps }
  var name: String
  // Half the width of a person or curtain in front, and its speed along z.
  var width = 0.0, walk = 0.0, person = true
  // Where its middle starts, along z from the end of the way. A curtain of
  // 0.7 reaches into the phone's view unless it is at 0.3.
  var along: Double?
  // Seconds from the start of the hover until it moves.
  var after = 1.5
  // The walls repeat after `period` metres, but for the share `unique`.
  var period = 0.0, unique = 0.0
  var drift = SIMD3<Double>.zero
  var feed = Feed.zero
  // What the readings are off by, in the drone's own axes.
  var offset = SIMD3<Double>(0.04, -0.04, 0.04)
  // Speed on the way out.
  var way = 0.3
  // Stop turning here, with the phone's view still at the edge of the
  // picture, and turn on a second after the drone has stopped.
  var pause = 9.0
  // Turn back to the phone's view after this time.
  var away = 99.0
  var seconds = 11.0
  var seed: UInt64 = 1
}

// A bare box with two scales of pigment on its walls.
private func picture(
  _ c: SIMD3<Double>, _ yaw: Double, _ time: Double, _ f: Adrift, walked: Double,
  at stand: SIMD3<Double>
) -> SpinScan.Keyframe {
  let w = 480
  let h = 270
  var luma = [UInt8](repeating: 0, count: w * h)
  var depth = [Float](repeating: 0, count: w * h)
  func grain(_ a: Double, _ b: Double, _ id: Int) -> Double {
    func mix(_ a: Double, _ b: Double, _ c: Int) -> Int {
      let n = Int(a.rounded(.down)) &* 1_000_003 &+ Int(b.rounded(.down)) &* 7919 &+ c
      var h = UInt64(bitPattern: Int64(n)) &* 0x9E37_79B9_7F4A_7C15
      h = (h ^ (h >> 31)) &* 0xBF58_476D_1CE4_E5B9
      return Int((h ^ (h >> 29)) >> 56)
    }
    return Double(mix(a * 7, b * 7, id) / 2 + mix(a * 23, b * 23, id + 20) / 4)
  }
  for j in 0..<h {
    let v = (0.5 - (Double(j) + 0.5) / Double(h)) / Room.lens.fy
    for i in 0..<w {
      let u = ((Double(i) + 0.5) / Double(w) - 0.5) / Room.lens.fx
      let ray = SIMD3(cos(yaw) * u - sin(yaw), v, -sin(yaw) * u - cos(yaw))
      let x = ((ray.x < 0 ? -2.5 : 2.5) - c.x) / ray.x
      let y = ((ray.y < 0 ? 0 : 2.8) - c.y) / ray.y
      let z = ((ray.z < 0 ? -4.0 : 3.0) - c.z) / ray.z
      var t = min(x, y, z)
      let p = c + ray * t
      var a = t == x ? p.z : p.x
      var b = t == y ? p.z : p.y
      var id = t == x ? (ray.x < 0 ? 1 : 2) : t == y ? (ray.y < 0 ? 3 : 4) : ray.z < 0 ? 5 : 6
      if f.width > 0 && ray.x > 0 {
        let q = (stand.x - c.x) / ray.x
        let p = c + ray * q
        // A person leaves the view, a curtain blows along its rail.
        let middle = stand.z + (f.person ? walked : 0)
        if q > 0 && q < t && abs(p.z - middle) < f.width && p.y < (f.person ? 1.75 : 3) {
          (t, a, b, id) = (q, p.z - walked, p.y, 7)
        }
      }
      var g = grain(a, b, id)
      if f.period > 0 {
        let m = a - f.period * (a / f.period).rounded(.down)
        g = id == 3 || id == 4 ? 60 : grain(m, b, id) * (1 - f.unique)
        if id != 3 && id != 4 { g += grain(a, b, id + 50) * f.unique }
      }
      luma[j * w + i] = UInt8(clamping: Int(30 + g))
      depth[j * w + i] = Float(t)
    }
  }
  return .init(
    picture: CameraFrame(time: time, width: w, height: h, luma: luma, lens: Room.lens),
    depth: DepthView(
      time: time, width: w, height: h, metres: depth, lens: Room.lens,
      camera: Room.pose(c.x, c.z, yaw: yaw, y: c.y), relativeError: 0.01))
}

// The largest error in units of the stated limit, and the number of locks.
@discardableResult func hover(_ tracker: isolated DroneTracker, _ f: Adrift, quiet: Bool = false)
  throws -> (worst: Double, locks: Int, speed: Double)
{
  let turn = 1.5
  let hover = turn / 0.4
  let start = SIMD3<Double>(0, 1.3, 0)
  let end = start + SIMD3(0, 0, -f.way * hover)
  let stand = end + SIMD3(f.person ? 0.9 : 1.1, 0, f.along ?? (f.person ? 0.05 : 0))
  func rate(_ t: Double) -> SIMD3<Double> {
    let q = t - hover
    if q < 0 { return [0, 0, -f.way] }
    if q < 0.2 { return [0, 0, -f.way * (1 - q / 0.2)] }
    return f.drift * min(1, (q - 0.2) / 0.2)
  }
  func heading(_ t: Double) -> Double {
    if f.pause < turn && t < hover + f.away {
      return min(turn, min(f.pause, 0.4 * t) + max(0, 0.4 * (t - hover - 1)))
    }
    return t < hover ? 0.4 * t : t < hover + f.away ? turn : max(0, turn - 0.5 * (t - hover - f.away))
  }
  let key = picture(start, 0, 0, f, walked: 0, at: stand)
  try tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  var seed = f.seed
  var p = start
  var truth = [Double: SIMD3<Double>]()
  var locks = 0
  var worst = 0.0
  var speed = 0.0
  for n in 0..<Int((hover + f.seconds) * 10) {
    let t = Double(n) / 10
    let yaw = heading(t)
    let v = rate(t - 0.085)
    let body = SIMD3(cos(yaw) * v.x + sin(yaw) * v.z, v.y, cos(yaw) * v.z - sin(yaw) * v.x)
    var said = body - f.offset
    if f.feed != .offset || t < hover { said = (said * 10).rounded(.toNearestOrEven) / 10 }
    if f.feed == .zero && t > hover + 0.3 { said = .zero }
    let packet = Telemetry(
      receivedAt: t - 0.03, flight: .flying, height: (p.y * 10).rounded() / 10, velocity: said,
      attitude: [0, yaw + 0.47, 0], gimbalPitch: 0, sourceOrder: UInt64(n + 1))
    let walked = max(0, t - hover - f.after) * f.walk
    let frame = Noise.add(picture(p, -yaw, t, f, walked: walked, at: stand).picture, &seed)
    truth[t] = p
    let result = tracker.track(frame, telemetry: packet)
    let now = p
    for j in 0..<100 { p += rate(t + Double(j) / 1000) / 1000 }
    if let place = result.place, let then = truth[place.pictureTime] {
      let d = place.position - then
      let past = hypot(d.x, d.z) > place.horizontalLimit
      #expect(quiet || !past, "\(f.name), place at \(t)")
    }
    guard result.usableLock, let body = result.body else { continue }
    locks += 1
    let error = distance(body.position - now), limit = result.positionBound(age: 0)
    worst = max(worst, error / limit)
    #expect(quiet || error <= limit, "\(f.name), at \(t): \(error) m, stated \(limit)")
    if let velocity = result.velocity {
      let ratio = distance(velocity - rate(t)) / (3 * result.velocityError)
      speed = max(speed, ratio)
      #expect(quiet || ratio <= 1, "\(f.name), speed at \(t)")
    }
  }
  return (worst, locks, speed)
}

// Each of the flights below once stood outside its limit.
private func holds(_ flights: [Adrift]) async throws {
  for flight in flights {
    let result = try await hover(DroneTracker(), flight)
    #expect(result.locks > 20, "\(flight.name)")
  }
}

@Test func aWalkerCannotCarryThePlaceAway() async throws {
  try await holds([
    Adrift(name: "person left", width: 0.4, walk: -0.12, offset: [-0.04, 0.04, 0.04]),
    Adrift(name: "person left again", width: 0.4, walk: -0.12, seed: 2),
    Adrift(name: "person right", width: 0.4, walk: 0.08, seed: 2),
  ])
}

// The drone drifts just as fast, behind readings of zero. Nothing moves in
// the picture, and nothing but the readings' own band tells.
@Test func aWalkerBesideADriftingDrone() async throws {
  try await holds([
    Adrift(
      name: "both left", width: 0.4, walk: -0.05, drift: [0, 0, -0.05],
      offset: [0.04, -0.04, -0.04], seed: 5),
    Adrift(
      name: "both right", width: 0.3, walk: 0.03, drift: [0, 0, 0.03],
      offset: [0.04, 0.04, -0.04]),
  ])
}

@Test func aReturnToTheWrongTile() async throws {
  try await holds([
    Adrift(
      name: "weak tiles", period: 0.2, unique: 0.3, drift: [0.09, 0, 0],
      offset: [-0.04, 0.04, 0.04], away: 2.5),
    Adrift(
      name: "half tiles", period: 0.2, unique: 0.5, drift: [-0.09, 0, 0],
      offset: [-0.04, 0.04, -0.04], away: 2.5, seed: 5),
    Adrift(
      name: "half tiles, soon back", period: 0.2, unique: 0.5, drift: [-0.09, 0, 0],
      offset: [-0.04, -0.04, -0.04], away: 1.5, seed: 7),
    Adrift(
      name: "small tiles", period: 0.18, unique: 0.3, drift: [-0.07, 0, 0], feed: .offset,
      offset: [0.04, 0.04, -0.04], away: 4),
  ])
}

@Test func aPatternCannotStretchTheWay() async throws {
  try await holds([
    Adrift(
      name: "30 cm", period: 0.3, unique: 0.15, feed: .offset, offset: [0.04, -0.04, -0.04],
      seconds: 0.3, seed: 22),
    Adrift(
      name: "40 cm", period: 0.4, unique: 0.3, feed: .offset, offset: [0.04, 0.04, -0.04],
      seconds: 0.3, seed: 20),
  ])
}

// The last fix on the scan comes at rest, so late readings charge next to
// nothing. Each term for what the pictures cannot show has to hold alone.
@Test func aHoverPastTheEdgeOfTheScan() async throws {
  try await holds([
    Adrift(
      name: "person along", width: 0.4, walk: 0.05, after: 1, drift: [0, 0, 0.04],
      offset: [-0.04, 0.04, -0.04], pause: 0.7, seed: 6),
    Adrift(
      name: "curtain along", width: 0.7, walk: -0.12, person: false, after: 0.5,
      drift: [0, 0, -0.09], offset: [0.04, 0.04, -0.04], pause: 0.9, seed: 9),
  ])
}
