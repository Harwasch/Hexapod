import Foundation
import Testing

@testable import AppSupport

@Test func blockCameraUsesTheFourSidesInScanSpace() throws {
  let scan = BlockCamera.Pose(x: [0, 0, -1], z: [1, 0, 0], at: [10, 2, 7])
  let camera = BlockCamera(camera: .init(at: [11, 3, 5]), width: 400, height: 800, scale: 3,
    degrees: 90, horizontal: false)
  let view = try #require(camera.view(in: scan))
  #expect(view.eye == [2, 1, 1])
  #expect(abs(view.pixels - 800) < 1e-6)
  #expect(view.planes.count == 4)
  func seen(_ x: Double, _ y: Double, _ z: Double) -> Bool {
    let p = SIMD3(x, y, z)
    return view.inSight(.init(low: p, high: p))
  }
  #expect(seen(4, 2.99, 1.99))
  #expect(!seen(4, 3.01, 1) && !seen(4, -1.01, 1))
  #expect(!seen(4, 1, -0.01) && !seen(4, 1, 2.01))
  #expect(seen(2.00001, 1, 1) && seen(1e8, 1, 1) && !seen(1, 1, 1))
  let rotated = BlockCamera.Pose(x: [0, 0, 1], z: [-1, 0, 0])
  let wide = BlockCamera(camera: rotated, width: 400, height: 800, scale: 1, degrees: 90, horizontal: true)
  let other = try #require(wide.view(in: .init()))
  #expect(abs(other.pixels - 200) < 1e-6)
  #expect(other.inSight(.init(low: [1, 1.9, 0], high: [1, 2.1, 0])))
  #expect(!other.inSight(.init(low: [1, 2.1, 0], high: [1, 2.2, 0])))
  #expect(BlockCamera(camera: rotated, width: 0, height: 100, scale: 2, degrees: 55, horizontal: true)
    .view(in: scan) == nil)
}

@Test func blockSurfaceRejectsZeroedMeshoptBadIndicesAndWrongBounds() throws {
  let points = [Float](arrayLiteral: 0, 0, 0, 16, 0, 0, 0, 0.1, 16).withUnsafeBytes { Data($0) }
  let uv = Data(repeating: 1, count: 24)
  let root = try blockFloor(1)[0]
  func valid(_ data: Data, _ indices: [UInt8], _ offset: Float = 0, _ texture: Data? = nil) -> Bool {
    var transform = PlaceModelGeometry.Transform(), surface = BlockSurface()
    transform.at.x = offset
    return surface.add(points: data, uv: texture ?? uv, indices: Data(indices), stride: 1, transform: transform)
      && surface.agrees(with: root)
  }
  #expect(valid(points, [0, 1, 2], 0.001))
  #expect(!valid(points, [0, 1, 2], 0.003))
  #expect(!valid(points, [0, 1, 2], -0.003))
  func simplified(_ x: Float, _ y: Float, _ z: Float) -> Bool {
    let packed: [Float] = [0, 0, 0, x, 0, 0, 0, y, z]
    return valid(packed.withUnsafeBytes { Data($0) }, [0, 1, 2])
  }
  #expect(simplified(8, 0.05, 8))
  #expect(!simplified(7.99, 0.1, 16))
  #expect(!simplified(16, 0.049, 16))
  #expect(!simplified(16, 0.1, 7.99))
  let flat = Block(id: 0, parent: -1, children: [], error: 0,
    box: .init(low: .zero, high: [16, 0.05, 16]), geometry: root.geometry, pictures: [], start: 0, length: 4)
  var floor = BlockSurface(), flatten = PlaceModelGeometry.Transform()
  flatten.y = .zero
  let added = floor.add(points: points, uv: uv, indices: Data([0, 1, 2]), stride: 1, transform: flatten)
  #expect(added)
  #expect(floor.agrees(with: flat))
  #expect(!valid(Data(count: points.count), [0, 1, 2]))
  #expect(!valid(points, [0, 0, 0]))
  #expect(!valid(points, [0, 1, 3]))
  #expect(!valid(points, [0, 1, 2], 0, Data(count: 24)))
  #expect(!valid(points, [0, 1, 2], .nan))
}

@Test func blockTextureBudgetIncludesTilesAndAlpha() {
  let picture = Block.Picture(width: 7, height: 5, kind: .ktx2)
  #expect(picture.levels == 96)
  for format: UInt in [178, 179, 180, 181, 186, 204] {
    #expect(picture.accepts(width: 7, height: 5, format: format, allocated: picture.allocation))
  }
  #expect(!picture.accepts(width: 7, height: 5, format: 180, allocated: picture.allocation + 1))
  #expect(!picture.accepts(width: 7, height: 4, format: 180, allocated: 96))
  #expect(!picture.accepts(width: 7, height: 5, format: 70, allocated: 96))
  #expect(!picture.accepts(width: 7, height: 5, format: 180, allocated: 0))
}

@Test func blockDetailTracksOnlyTheMatchingPlaceLayer() throws {
  let h = try BlockHarness()
  defer { h.clean() }
  let part = PlaceModelPart(version: 2, pose: nil)
  let old = PlaceModels(feed: h.feed, parts: [part])
  var latest = part
  latest.blockVersion = 7
  let new = PlaceModels(feed: h.feed, parts: [latest])
  #expect(BlockDetail(old, loaded: old, testing: false) == nil)
  #expect(BlockDetail(new, loaded: nil, testing: false) == nil)
  #expect(BlockDetail(new, loaded: old, testing: true) == nil)
  #expect(BlockDetail(new, loaded: old, testing: false)?.versions == [7])
  #expect(BlockDetail(new, loaded: PlaceModels(feed: h.feed, parts: []), testing: false) == nil)
}

@Test func blockDisplaySwapsOnlyWholePreparedGroups() {
  typealias Ticket = BlockLoader.Ticket
  let tickets = (0...4).map { Ticket(key: .init(model: 0, version: 7, id: $0)) }
  let root: Set = [tickets[0]], children = Array(tickets.dropFirst())
  let full = BlockDisplay(draw: children, versions: [7], ready: Set(tickets), previous: root)
  #expect(full.attach == Set(children) && full.detach == root && full.detailed == [0])
  let incomplete = BlockDisplay(draw: children, versions: [7], ready: Set(tickets.dropLast()), previous: root)
  #expect(incomplete.shown.isEmpty && incomplete.detach == root && incomplete.detailed.isEmpty)
  let replaced = BlockDisplay(draw: children, versions: [8], ready: Set(tickets), previous: full.shown)
  #expect(replaced.detach == Set(children) && replaced.shown.isEmpty && replaced.detailed.isEmpty)
}

@Test @MainActor func blockPlaybackTrailsTheCameraSleepsAndStopsInBackground() async throws {
  let h = try BlockHarness(depth: 0)
  defer { h.clean() }
  var position = 0.0, samples = [Double]()
  let playback = BlockPlayback(loader: h.loader, clock: h.time.clock, camera: {
    samples.append(position)
    return [h.input(x: position)]
  }, display: { _ in })
  playback.changed()
  while samples.isEmpty { await Task.yield() }
  for i in 1...15 {
    position = Double(i)
    playback.changed()
  }
  while h.time.waiting == 0 { await Task.yield() }
  h.time.advance(0.099)
  #expect(samples == [0])
  await h.loader.finishOpening()
  h.time.advance(0.001)
  await h.server.arrival(0)
  #expect(samples == [0, 15])
  playback.setBackground(true)
  while !h.server.pending.isEmpty || h.time.waiting > 0 { await Task.yield() }
  playback.changed()
  playback.warning()
  playback.warning()
  while await h.loader.ceiling != 8 << 20 { await Task.yield() }
  #expect(await h.loader.bytes == 0)
  #expect(h.server.cancelled == [0])
  h.time.advance(10)
  #expect(samples == [0, 15])
  playback.setBackground(false)
  await h.server.arrival(1)
  #expect(samples == [0, 15, 15])
  playback.changed()
  while h.time.waiting == 0 { await Task.yield() }
  playback.close()
  await h.loader.close()
  while h.time.waiting != 0 { await Task.yield() }
  #expect(h.server.pending.isEmpty)
}

@Test func blockLoaderWaitsForCancelledDecodeBeforeTheNextHandoff() async throws {
  let h = try BlockHarness(depth: 1)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  for id in h.server.pending { h.server.answer(id) }
  await h.loader.finishReads()
  let root = try #require(await h.loader.refresh().prepare)
  await h.loader.standing(root.ticket)
  let child = try #require(await h.loader.refresh().prepare)
  #expect(child.block.id == child.ticket.key.id)
  let moved = await h.loader.update([h.input(y: 400)])
  #expect(moved.remove == [child.ticket])
  _ = await h.loader.update([h.input()])
  await h.loader.finishReads()
  #expect(await h.loader.refresh().prepare == nil)
  await h.loader.removed(child.ticket)
  let next = try #require(await h.loader.refresh().prepare)
  await h.loader.returnWork(next)
  let paused = await h.loader.suspend()
  #expect(paused.remove.isEmpty && paused.draw == [root.ticket])
  #expect(await h.loader.bytes == root.block.residentBytes)
  await h.loader.close()
  #expect(await h.loader.bytes == 0)
}

@Test @MainActor func blockSessionKeepsTheOpeningFocusAndWarningsWhenTheSceneChanges() {
  let viewer = PlaceViewer()
  viewer.centre()
  let visit = BlockSession(focus: viewer.focus, available: 1000)
  viewer.blockSession = visit
  viewer.centre()
  visit.warning()
  visit.warning()
  #expect(viewer.blockSession?.focus == 1 && viewer.focus == 2)
  #expect(viewer.blockSession?.ceiling == 100)
}

@Test @MainActor func blockRetirementWaitsForBothNodeAndTransactionBeforeReopening() async throws {
  let h = try BlockHarness(depth: 0)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.arrival(1)
  h.server.answer(1)
  await h.loader.finishReads()
  let work = try #require(await h.loader.refresh().prepare)
  await h.loader.standing(work.ticket)
  let dropped = await h.loader.suspend(warnings: 7)
  #expect(dropped.remove == [work.ticket])
  let visit = BlockSession(focus: 0, available: 1 << 30)
  var node: BlockRetirement? = visit.retire(h.loader, work.ticket)
  var transaction = node
  var opened = false
  visit.afterRelease { opened = true }
  node = nil
  #expect(await h.loader.bytes == work.block.residentBytes)
  #expect(!opened && transaction != nil)
  transaction = nil
  while !opened { await Task.yield() }
  #expect(await h.loader.bytes == 0)
  await h.loader.close()
}

@Test func blockBackgroundRetainsTheCutAndShedsDetailOnlyUnderPressure() async throws {
  let h = try BlockHarness(depth: 1, ceiling: 6 << 20)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  for id in h.server.pending { h.server.answer(id) }
  await h.loader.finishReads()
  while let work = await h.loader.refresh().prepare { await h.loader.standing(work.ticket) }
  let drawn = await h.loader.update([h.input(x: 7)])
  let held = await h.loader.bytes
  #expect(drawn.draw.count == 4)
  let paused = await h.loader.suspend()
  #expect(paused.draw == drawn.draw && paused.remove.isEmpty && paused.prepare == nil)
  #expect(await h.loader.bytes == held)
  #expect(await h.loader.alarm == nil)
  let resumed = await h.loader.update([h.input(x: 7)])
  #expect(resumed.draw == drawn.draw && resumed.prepare == nil)
  #expect(await h.loader.reads.isEmpty)
  let stillFits = await h.loader.suspend(warnings: 1)
  #expect(stillFits.draw == drawn.draw && stillFits.remove.isEmpty)
  let tight = await h.loader.suspend(warnings: 1)
  #expect(tight.draw.map { $0.key.id } == [0] && !tight.remove.isEmpty)
  #expect(await h.loader.bytes == held)
  for ticket in tight.remove { await h.loader.removed(ticket) }
  #expect(await h.loader.bytes <= 1536 << 10)
  let tiny = await h.loader.suspend(warnings: 2)
  #expect(tiny.draw.isEmpty && tiny.levelZero == [0])
  #expect(await h.loader.reads.isEmpty)
  #expect(await h.loader.alarm == nil)
  await h.loader.close()
  #expect(await h.loader.bytes == 0)
}

@Test @MainActor func blockPreparationWaitsForTheViewEvenWhenCancelled() async throws {
  var modes = [TexturedWalls.Faces]()
  let prepared = await TexturedWalls.Faces.cullBack.prepareBoth { modes.append($0); return true }
  #expect(prepared)
  #expect(modes == [.doubleSided, .cullBack])
  modes.removeAll()
  let failed = await TexturedWalls.Faces.doubleSided.prepareBoth { modes.append($0); return false }
  #expect(!failed && modes == [.cullBack])

  let h = try BlockHarness(depth: 0)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.arrival(1)
  h.server.answer(1)
  await h.loader.finishReads()
  let work = try #require(await h.loader.refresh().prepare)
  var callback: CheckedContinuation<Bool, Never>?
  modes.removeAll()
  let prepare = Task {
    await TexturedWalls.Faces.cullBack.prepareBoth { mode in
      modes.append(mode)
      return await withCheckedContinuation { callback = $0 }
    }
  }
  while callback == nil { await Task.yield() }
  let paused = await h.loader.suspend()
  #expect(paused.remove == [work.ticket])
  prepare.cancel()
  #expect(await h.loader.bytes == work.block.readBytes)
  callback?.resume(returning: true)
  #expect(await prepare.value == false)
  #expect(modes == [.doubleSided])
  await h.loader.removed(work.ticket)
  #expect(await h.loader.bytes == 0)
  await h.loader.close()
}

@Test @MainActor func blockFirstLayoutWakesAnInitiallyEmptyViewport() async throws {
  let h = try BlockHarness(depth: 0)
  defer { h.clean() }
  var laidOut = false, samples = 0
  let playback = BlockPlayback(loader: h.loader, clock: h.time.clock, camera: {
    samples += 1
    return laidOut ? [h.input()] : nil
  }, display: { _ in })
  playback.changed()
  while samples == 0 { await Task.yield() }
  #expect(h.server.log.isEmpty)
  laidOut = true
  playback.changed()
  while h.time.waiting == 0 { await Task.yield() }
  h.time.advance(0.1)
  await h.server.arrival(0)
  playback.close()
  await h.loader.close()
}
