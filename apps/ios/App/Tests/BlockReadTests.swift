import Foundation
import Testing
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

@testable import AppSupport

@Test func blockReadRequiresExactRangesAndKeepsCredentialsAtTheAPI() throws {
  let h = try BlockHarness()
  defer { h.clean() }
  let range = BlockRange(feed: h.feed, version: 12, start: 55, lengths: [4, 4])
  #expect(range.request.url?.path.hasSuffix("/previews/12") == true)
  #expect(range.request.url?.query == nil)
  #expect(range.request.value(forHTTPHeaderField: "Authorization") != nil)
  #expect(range.request.value(forHTTPHeaderField: PhoneHistory.header) != nil)
  #expect(range.request.value(forHTTPHeaderField: "Range") == "bytes=55-62")
  var next = range.request
  next.setValue(nil, forHTTPHeaderField: "Range")
  #expect(range.redirect(next).value(forHTTPHeaderField: "Authorization") != nil)
  next.url = URL(string: "https://storage.invalid/file")
  let clean = range.redirect(next)
  #expect(clean.value(forHTTPHeaderField: "Authorization") == nil)
  #expect(clean.value(forHTTPHeaderField: PhoneHistory.header) == nil)
  #expect(clean.value(forHTTPHeaderField: "Range") == "bytes=55-62")
  #expect(try range.expected(status: 206, contentRange: "bytes 55-62/63") == [4, 4])
  #expect(throws: URLError.self) { try range.expected(status: 200, contentRange: "bytes 55-62/63") }
  for value in [nil, "bytes 56-63/100", "bytes 55-61/62", "bytes 55-62/62", "bytes 55-62/*",
    "bytes 55-63/100", "bytes 55-62/9223372036854775808"] {
    #expect(throws: URLError.self) { try range.expected(status: 206, contentRange: value) }
  }
  let first = BlockRange(feed: h.feed, version: 12, start: 0, lengths: [BlockPack.first])
  #expect(try first.expected(status: 206, contentRange: "bytes 0-99/100") == [100])
  #expect(throws: URLError.self) { try first.expected(status: 206, contentRange: "bytes 0-99/101") }
}

@Test func blockReadGetsTheWholeLongIndexAndReopensItOffline() async throws {
  let h = try BlockHarness(depth: 5)
  defer { h.clean() }
  try await h.start([h.input(y: 400)])
  let end = h.blocks[0].start
  #expect(end > BlockPack.first)
  for (i, length) in [BlockPack.first, end, 4].enumerated() {
    await h.server.arrival(i)
    #expect(h.server.log[i].lengths == [length])
    h.server.answer(i)
    await h.loader.finishReads()
    if i < 2 { _ = await h.loader.refresh() }
  }
  let work = try #require(await h.loader.refresh().prepare)
  await h.loader.standing(work.ticket)
  await h.loader.close()
  let offline = BlockLoader(feed: h.feed, store: PlaceModelStore(cache: h.cache), ceiling: 32 << 20) { _ in
    Issue.record("An offline visit tried to fetch")
    throw URLError(.notConnectedToInternet)
  }
  _ = await offline.update([h.input(y: 400)])
  await offline.finishOpening()
  for _ in 0..<3 {
    _ = await offline.refresh()
    await offline.finishReads()
  }
  let saved = try #require(await offline.refresh().prepare)
  #expect(saved.data == work.data)
  await offline.close()
}

@Test func blockStoreRefetchesOnlyDamagedPartsAndNeverRecreatesAPlace() async throws {
  let h = try BlockHarness(depth: 1)
  defer { h.clean() }
  try await h.index()
  _ = await h.loader.refresh()
  await h.server.waiting(2)
  for id in h.server.pending { h.server.answer(id) }
  await h.loader.finishReads()
  await h.loader.close()

  let fm = FileManager.default
  let folder = h.folder.appendingPathComponent("blocks")
  let files = try fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
  #expect(files.count == 6)
  let index = try #require(files.first { $0.lastPathComponent.hasPrefix("7.-1.") })
  let bad = try #require(files.first { $0.lastPathComponent.hasPrefix("7.2.") })
  try Data([1, 2]).write(to: index)
  try Data([1, 1, 1, 1]).write(to: bad)
  let loader = BlockLoader(feed: h.feed, store: h.store, ceiling: 32 << 20, clock: h.time.clock, fetch: h.server.fetch)
  _ = await loader.update([h.input()])
  await loader.finishOpening()
  _ = await loader.refresh()
  await h.server.arrival(3)
  #expect(h.server.log[3].start == 0)
  h.server.answer(3)
  await loader.finishReads()
  _ = await loader.refresh()
  await h.server.arrival(4)
  #expect(h.server.log[4].start == h.blocks[2].start)
  #expect(h.server.log[4].lengths == [4])
  await h.store.keep([])
  h.server.answer(4)
  await loader.finishReads()
  #expect(!fm.fileExists(atPath: h.folder.path))
  await loader.close()
}

@Test func blockStoreEvictsByUseAcrossPlacesAndOnlyReplacesBlockFiles() throws {
  let fm = FileManager.default
  let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? fm.removeItem(at: root) }
  let a = UUID(), b = UUID(), visit = UUID()
  let data = Data([1, 2, 3, 4])
  let old = BlockStore.Key(scene: a, version: 7, id: 0)
  let older = BlockStore.Key(scene: b, version: 2, id: 0)
  let new = BlockStore.Key(scene: a, version: 7, id: 1)
  let other = BlockStore.Key(scene: a, version: 7, id: 2)
  let place = root.appendingPathComponent(a.uuidString)
  for scene in [a, b] {
    try fm.createDirectory(at: root.appendingPathComponent(scene.uuidString), withIntermediateDirectories: true)
  }
  let existing = ["1.glb", "card.png", "card.json", "model.json"]
  for name in existing { try data.write(to: place.appendingPathComponent(name)) }
  let time = BlockTime()
  var store = BlockStore(root: root, limit: 8, now: { Date(timeIntervalSince1970: time.clock.now()) })
  store.open(a, versions: [7], visit: visit)
  store.write(data, key: old, visit: visit)
  store.close(a, visit: visit)
  time.advance(1)
  store.open(b, versions: [2], visit: visit)
  store.write(data, key: older, visit: visit)
  store.close(b, visit: visit)
  time.advance(1)
  store.open(a, versions: [7], visit: visit)
  #expect(store.read(old, visit: visit, limit: 4) == data)
  store.close(a, visit: visit)
  store.open(a, versions: [7], visit: visit)
  store.write(data, key: new, visit: visit)
  #expect(store.size(older) == nil)
  #expect(store.read(old, visit: visit, limit: 4) == data)
  store.write(data, key: other, visit: visit)
  #expect(store.size(other) == nil)
  #expect(store.size(new) == 4)
  store.open(a, versions: [8], visit: UUID())
  store.write(data, key: old, visit: visit)
  #expect(try fm.contentsOfDirectory(atPath: place.appendingPathComponent("blocks").path).isEmpty)
  #expect(try Set(fm.contentsOfDirectory(atPath: place.path)) == Set(existing + ["blocks"]))
}

@Test func blockReadRecoversATruncatedLongIndexAfterRestart() async throws {
  let h = try BlockHarness(depth: 5)
  defer { h.clean() }
  let index = floorIndex(5)
  let folder = h.folder.appendingPathComponent("blocks")
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
  try index.dropLast(20).write(to: folder.appendingPathComponent("7.-1.\(UploadDiff.digest(index))"))
  try await h.start([h.input(y: 400)])
  for _ in 0..<4 {
    await h.loader.settle(h.server)
    if let id = h.server.pending.first { h.server.answer(id) }
    await h.loader.finishReads()
    if await h.loader.indexes[0] != nil { break }
    _ = await h.loader.refresh()
  }
  #expect(h.server.log.map(\.lengths) == [[BlockPack.first], [index.count]])
  #expect(await h.loader.indexes[0]?.count == h.blocks.count)
  await h.loader.close()
}

@Test func blockReadSharesConnectionsButKeepsResponsesAndCancellationSeparate() async throws {
  let h = try BlockHarness()
  defer { h.clean() }
  let session = BlockRange.session
  #expect(session.configuration.urlCache == nil && !session.configuration.httpShouldSetCookies)
  #expect(session.delegateQueue.maxConcurrentOperationCount == 1)
  let delegate = try #require(session.delegate as? BlockRange.Forwarder)
  let range = BlockRange(feed: h.feed, version: 12, start: 55, lengths: [2, 2])
  let a = session.dataTask(with: range.request), b = session.dataTask(with: range.request)
  let (first, rejected) = AsyncThrowingStream<BlockRange.Reply, any Error>.makeStream()
  let (second, accepted) = AsyncThrowingStream<BlockRange.Reply, any Error>.makeStream()
  let left = BlockRange.Receiver(range, rejected), right = BlockRange.Receiver(range, accepted)
  defer { withExtendedLifetime((left, right)) {} }
  a.delegate = left
  b.delegate = right
  let url = try #require(range.request.url)
  let whole = try #require(HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil))
  delegate.urlSession(session, dataTask: a, didReceive: whole) { #expect($0 == .cancel) }
  a.cancel()
  let partial = try #require(HTTPURLResponse(url: url, statusCode: 206, httpVersion: nil,
    headerFields: ["Content-Range": "bytes 55-58/90"]))
  delegate.urlSession(session, dataTask: b, didReceive: partial) { #expect($0 == .allow) }
  delegate.urlSession(session, dataTask: b, didReceive: Data([1, 2, 3, 4]))
  delegate.urlSession(session, task: b, didCompleteWithError: nil)
  b.cancel()
  var bad = first.makeAsyncIterator(), good = second.makeAsyncIterator()
  await #expect(throws: URLError.self) { _ = try await bad.next() }
  #expect(try await good.next()?.parts == [Data([1, 2]), Data([3, 4])])
}
