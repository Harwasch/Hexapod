import DroneKit
import DroneTrack
import Foundation
import Testing

// A narrower live lens and a turn about the optical axis. The scan and
// exposure are separate renders. Nothing in telemetry gives world yaw.
private func turned(_ frame: CameraFrame) -> CameraFrame {
  let zoom = 1.4
  let angle = 0.24
  var result = frame
  result.lens = Lens(
    fx: frame.lens.fx * zoom, fy: frame.lens.fy * zoom, cx: 0.5, cy: 0.5, calibrated: true)
  for j in 0..<270 {
    for i in 0..<480 {
      let x = (Double(i) - 239.5) / zoom
      let y = (Double(j) - 134.5) / zoom
      let u = Int(240 + cos(angle) * x - sin(angle) * y)
      let v = Int(135 + sin(angle) * x + cos(angle) * y)
      result.luma[j * 480 + i] = frame.luma[v * 480 + u]
    }
  }
  return result
}

@Test func placeSearchAttacks() async throws {
  try await attacks(DroneTracker())
}

private func attacks(_ tracker: isolated DroneTracker) async throws {
  let scan = [-0.12, 0, 0.12].enumerated().map { i, x in
    Room.view(Room.pose(x), Double(i) / 4)
  }
  let live = Room.view(Room.pose(0.018), 1).picture
  let query = turned(live)
  func check(
    _ tracker: isolated DroneTracker, _ label: String, _ keys: [SpinScan.Keyframe],
    _ frame: CameraFrame,
    expectLock: Bool? = false
  ) async throws {
    do {
      try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
    } catch {
      #expect(label == "sparse" || label == "wrong scale")
      return
    }
    // The first picture can start a search but cannot receive its own answer.
    var found = false
    for i in 0..<5 {
      var next = frame
      next.time += Double(i) * 0.10
      // One pixel per picture, equivalent to a small change in principal point.
      if i > 0 {
        for y in 0..<270 {
          let row = y * 480
          next.luma[(row + i)..<(row + 480)] = frame.luma[row..<(row + 480 - i)]
        }
        next.lens.cx += Double(i) / 480
      }
      let result = tracker.track(next, telemetry: nil)
      found = found || result.usableLock
      if result.usableLock, let p = result.camera {
        let error = distance(p.position - Room.pose(0.018).position)
        #expect(error <= min(0.20, result.positionBound(age: 0)), "\(label)")
        let truth = SIMD4<Double>(0, 0, -sin(0.12), cos(0.12))
        #expect(abs((p.rotation * truth).sum()) >= cos(.pi / 72), "\(label)")
      }
      #expect(tracker.takeDepth() == nil)
      await Task.yield()
    }
    if let expectLock { #expect(found == expectLock, "\(label)") }
  }
  var reflected = query
  for y in 0..<270 { reflected.luma[y * 480..<(y + 1) * 480].reverse() }
  try await check(tracker, "mirror", scan, reflected)
  var tiles = query
  for i in tiles.luma.indices { tiles.luma[i] = query.luma[(i / 480 % 32) * 480 + i % 32] }
  try await check(tracker, "tiles", scan, tiles)
  var twin = scan
  for i in twin.indices { twin[i].depth.camera.position.x += 4 }
  try await check(tracker, "equal shelves", scan + twin, query)
  try await check(
    tracker, "equal support, last slice", Array(repeating: scan, count: 4).flatMap { $0 } + twin,
    query)
  for i in twin.indices {
    // Reflect the scan path as well, so the mirror has consistent parallax.
    twin[i].depth.camera.position.x = 4 - scan[i].depth.camera.position.x
    for y in 0..<270 {
      twin[i].picture.luma[y * 480..<(y + 1) * 480].reverse()
      twin[i].depth.metres[y * 480..<(y + 1) * 480].reverse()
    }
  }
  try await check(tracker, "mirrored room", scan + twin, query)
  var wrong = scan
  for i in wrong.indices { wrong[i].depth.metres = wrong[i].depth.metres.map { 2 * $0 } }
  try await check(tracker, "wrong scale", wrong, query)
  for i in wrong.indices {
    for j in wrong[i].depth.metres.indices where j % 480 > 24 || j / 480 > 24 {
      wrong[i].depth.metres[j] = 0
    }
  }
  try await check(tracker, "sparse", wrong, query)
  var window = query
  var screen = query
  var person = query
  var moved = query
  let other = turned(Room.view(Room.pose(0.71), 1).picture)
  for i in query.luma.indices {
    let x = i % 480
    let y = i / 480
    window.luma[i] = UInt8((2 * Int(reflected.luma[i]) + Int(other.luma[i])) / 3)
    if x < 240 { person.luma[i] = UInt8(80 + y / 3) }
    if (120..<350).contains(x) { moved.luma[i] = other.luma[i] }
    screen.luma[i] =
      (60..<420).contains(x) && (34..<236).contains(y)
      ? query.luma[((y - 34) * 270 / 202) * 480 + (x - 60) * 480 / 360] : 20
  }
  try await check(tracker, "window reflection", scan, window)
  try await check(tracker, "display", scan, screen)
  try await check(tracker, "person covers half", scan, person, expectLock: nil)
  try await check(tracker, "moved objects", scan, moved, expectLock: nil)
  #if PLACE_REPLAY
    try await check(tracker, "unobstructed", scan, query, expectLock: true)
  #else
    try await check(tracker, "unobstructed", scan, query, expectLock: nil)
  #endif
}
