import Foundation
import Globe
import Testing
import Upload
@testable import AppSupport

private actor FlakyStore: FixtureCaptureServing {
  let error: any Error
  var calls = 0
  init(_ error: any Error) { self.error = error }
  func store(_ capture: LocalCapture, siteName: String?, siteID: UUID?) async throws -> UploadState {
    calls += 1
    throw error
  }
  func refine(_ capture: LocalCapture) async throws -> UploadState { throw error }
  func status(_ capture: LocalCapture) async throws -> CatalogCaptureState { throw error }
}

@MainActor private func scan() throws -> (LocalCapture, URL) {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  let folder = root.appendingPathComponent("Captures/" + UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  return (LocalCapture(directory: folder, upload: nil), root)
}

// A 378 MB upload from 2026-11-26 retried forever and the newest one stalled.
@Test @MainActor func transientFailuresBackOffInsteadOfRetryingForever() async throws {
  let (capture, root) = try scan()
  defer { try? FileManager.default.removeItem(at: root) }
  let api = FlakyStore(URLError(.timedOut))
  let queue = CaptureUploadQueue(fixtureAPI: api)
  var clock = Date(timeIntervalSince1970: 2_000_000_000)
  queue.now = { clock }
  await queue.enqueue(capture)
  await queue.enqueue(capture)
  #expect(await api.calls == 1)
  clock += 31
  await queue.enqueue(capture)
  #expect(await api.calls == 2)
  let book = try #require(UploadRetryBook.load(capture.uploadDirectory))
  #expect(book.failures == 2 && book.nextAttempt == clock + 60 && book.gaveUp == nil)
  // The local scan is never touched.
  #expect(FileManager.default.fileExists(atPath: capture.directory.path))
}

@Test @MainActor func terminalServerAnswerStopsUntilAPersonRetries() async throws {
  let (capture, root) = try scan()
  defer { try? FileManager.default.removeItem(at: root) }
  let api = FlakyStore(UploadError.http(410, detail: "stale upload"))
  let queue = CaptureUploadQueue(fixtureAPI: api)
  await queue.enqueue(capture)
  #expect(UploadRetryBook.load(capture.uploadDirectory)?.gaveUp == "rejected")
  #expect(queue.presentation(for: capture, backgrounded: false).phase == .failed)
  #expect(queue.presentation(for: capture, backgrounded: false).canRetry)
  await queue.enqueue(capture)
  #expect(await api.calls == 1)
  await queue.enqueue(capture, manual: true)
  #expect(await api.calls == 2)
}

@Test @MainActor func uploadsOlderThanTheLimitGiveUpWithoutCallingTheServer() async throws {
  let (capture, root) = try scan()
  defer { try? FileManager.default.removeItem(at: root) }
  let now = Date()
  UploadRetryBook(started: now - UploadRetryBook.maxAge - 60).save(capture.uploadDirectory)
  let api = FlakyStore(URLError(.timedOut))
  let queue = CaptureUploadQueue(fixtureAPI: api)
  queue.now = { now }
  await queue.enqueue(capture)
  #expect(await api.calls == 0)
  #expect(UploadRetryBook.load(capture.uploadDirectory)?.gaveUp == "expired")
  #expect(queue.presentation(for: capture, backgrounded: false).phase == .failed)
}

@Test func retryBookPolicy() {
  let start = Date(timeIntervalSince1970: 0)
  var book = UploadRetryBook(started: start)
  #expect(book.decide(now: start, manual: false) == .run)
  for _ in 0..<12 { book.failed(URLError(.networkConnectionLost), now: start) }
  #expect(book.nextAttempt == start + UploadRetryBook.cap)
  #expect(book.decide(now: start + 10, manual: false) == .wait(until: start + UploadRetryBook.cap))
  #expect(book.decide(now: start + 10, manual: true) == .run)
  #expect(!UploadRetryBook.terminal(UploadError.http(401)))
  #expect(!UploadRetryBook.terminal(UploadError.http(503)))
  #expect(!UploadRetryBook.terminal(UploadError.missingLocation))
  #expect(UploadRetryBook.terminal(UploadError.http(404)))
  #expect(UploadRetryBook.terminal(UploadError.changedArchive))
  book.restart(now: start + 100)
  #expect(book == UploadRetryBook(started: start + 100))
}
