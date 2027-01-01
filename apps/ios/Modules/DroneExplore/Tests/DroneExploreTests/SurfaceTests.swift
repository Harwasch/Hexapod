import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

private let eye = Point(0.08, 1.2, 0)
private let forward = Point(0, 0, -1)
private let probe = Point(repeating: 0.006)

private func wall(_ time: Double, scale: Double = 1, precise: Bool = false) -> DepthView {
  var d = DepthView(
    time: time, width: 17, height: 13, metres: Array(repeating: Float(1.6 * scale), count: 221),
    lens: SimulatedWorld.lens, camera: SimulatedWorld.pose(at: eye, yaw: 0),
    relativeError: precise ? 0.01 : 0.10)
  d.positionBound = 0.02
  return d
}

private func room() -> Survey {
  let world = SimulatedWorld()
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  survey.volume.ground = false
  survey.observe(wall(0, precise: true), spin: true)
  return survey
}

private func clear(_ map: Volume, _ metres: Double) -> Bool {
  let p = eye + forward * metres
  return map.freeTravel(from: p, along: forward, halfExtents: probe, limit: 0.001) == 0.001
}

@Test func explainedWallPreservesOnlyTheProvedPartOfTheVoxel() {
  var s = room()
  #expect(clear(s.volume, 1.2))
  s.observe(wall(1))
  #expect(clear(s.volume, 1.2))
  // The entire 2-sigma band still starts at 1.26 m. The end
  // of this motion enters it without crossing a voxel boundary.
  let p = eye + forward * 1.16
  #expect(s.volume.freeTravel(from: p, along: forward, halfExtents: probe, limit: 0.1) < 0.1)
  #expect(!clear(s.volume, 1.26))
  #expect(!clear(s.volume, 1.6))
  let old = s.volume
  s.volume.evidence.close(Key(p).tile)
  #expect(!clear(s.volume, 1.2))
  #expect(clear(old, 1.2))
}

@Test func emptySparseOrSplitPicturesCannotExplainAWall() {
  for missing in [Float.zero, .nan] {
    var s = room()
    var sparse = wall(1)
    sparse.metres = Array(repeating: missing, count: 221)
    s.observe(sparse)
    #expect(!clear(s.volume, 1.6))
    sparse.time = 2
    sparse.metres[110] = 1.6
    s.observe(sparse)
    #expect(!clear(s.volume, 1.2))
  }
  var s = room()
  var d = wall(1)
  for i in 0..<110 { d.metres[i] *= 0.88 }
  for i in 111..<221 { d.metres[i] *= 1.12 }
  s.observe(d)
  #expect(!clear(s.volume, 1.2))
  var unknown = Survey(volume: Volume(space: s.volume.space, launch: s.volume.launch))
  unknown.volume.mark(Key(eye + forward * 1.2), solid: false)
  unknown.observe(wall(1))
  #expect(!clear(unknown.volume, 1.2))
}

@Test func realForegroundClosesOnItsFirstPictureEvenIfItDominatesTheFit() {
  for scale in [0.9, 1, 1.1] {
    for gap in [0.30, 0.50, 1.0] {
      let surface = 1.6 - gap
      // Chair edge, person, swinging door, majority occluder, moved wall.
      for columns in [8...8, 7...9, 0...8, 1...15, 0...16] {
        var s = room()
        s.observe(wall(1, scale: scale))
        var d = wall(2, scale: scale)
        for y in 0..<d.height {
          for x in columns { d.metres[y * d.width + x] = Float(scale * surface) }
        }
        s.observe(d)
        #expect(!clear(s.volume, surface))
        #expect(!clear(s.volume, scale * surface))
      }
    }
  }
}

@Test func mergingCutsCannotDiscardEitherBandOrARealHit() {
  let a = BandFront(normal: [0, 0, -1], offset: 0.03)
  let b = BandFront(normal: [0.6, 0, -0.8], offset: 0.02)
  let k = Key(Point(0.08, 1.2, -1.2))
  let both = a.including(b)
  for x in -8...8 {
    for z in -8...8 {
      let p = k.centre + Point(Double(x), 0, Double(z)) / 100
      if both.clears(k, from: p, to: p, half: .zero) {
        #expect(a.clears(k, from: p, to: p, half: .zero))
        #expect(b.clears(k, from: p, to: p, half: .zero))
      }
    }
  }
  var map = room().volume
  map.mark(k, solid: true, band: 0.4, front: a)
  #expect(map.evidence.front(k) != nil)
  map.mark(k, solid: true)
  map.mark(k, solid: true, band: 0.4, front: a)
  #expect(map.evidence.front(k) == nil)
}

@Test func aMatchedWallCannotSupplyItsOwnPriorClearance() {
  let cell = Key(eye + forward * 1.2)
  let world = SimulatedWorld()
  for passed in [false, true] {
    var s = Survey(volume: Volume(space: world.space, launch: world.launch.position))
    s.volume.ground = false
    var spin = wall(0, precise: true)
    if !passed {
      for y in 5...7 {
        for x in 7...9 { spin.metres[y * spin.width + x] = 0 }
      }
      // Register the central wall endpoint from beyond the cell. That
      // proves the reference surface but says nothing about the near air.
      var near = wall(0, scale: 0.1, precise: true)
      near.camera.position = eye + forward * 1.44
      s.observe(near, spin: true)
    }
    s.observe(spin, spin: true)
    let rough = wall(1)
    #expect(s.surfaces.match(rough, volume: s.volume).contains(110))
    #expect((s.volume.state(cell) == .free) == passed)
    s.observe(rough)
    #expect(clear(s.volume, 1.2) == passed)
    for time in 2...5 {
      var silent = wall(Double(time))
      for y in 5...7 {
        for x in 7...9 { silent.metres[y * silent.width + x] = time.isMultiple(of: 2) ? .nan : 0 }
      }
      s.observe(silent)
      #expect(clear(s.volume, 1.2) == passed)
      #expect(!clear(s.volume, 1.26))
    }
  }
}

@Test func firstPersonReturnInTheRetainedFrontClosesItImmediately() {
  var s = room()
  s.observe(wall(1))
  let cell = Key(eye + forward * 1.2)
  #expect(s.volume.evidence.front(cell) != nil)
  #expect(clear(s.volume, 1.2))
  var person = wall(2)
  // Only the central ray changes. The surrounding wall still fits.
  person.metres[110] = 1.2
  #expect(!s.surfaces.match(person, volume: s.volume).isEmpty)
  s.observe(person)
  #expect(s.volume.evidence.front(cell) == nil)
  #expect(!clear(s.volume, 1.2))
  s.observe(wall(3))
  #expect(!clear(s.volume, 1.2))
}
