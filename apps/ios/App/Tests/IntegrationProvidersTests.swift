import Cloud
import EntitySchema
import Foundation
import Globe
import LiveSplat
import Testing
import Upload

@testable import AppSupport

@Test @MainActor func configuredCloudAndSiblingProvidersResolve() async throws {
  let suite = "hex.integration.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: suite))
  defer { defaults.removePersistentDomain(forName: suite) }
  let configuration = ServiceConfiguration(
    baseURL: URL(string: "https://fixture.invalid/api/v1"), writeToken: "fixture")
  let registry = PieceRegistry(defaults: defaults, configuration: configuration)
  #expect(registry.choice("deep") == "cloud")
  #expect(registry.choice("liveSplat") == "real")
  #expect(registry.choice("globe") == "real")
  #expect(try registry.deep.resolve("cloud") is CloudAnswerer)
  #expect(try registry.deep.resolve("fake") is FakeDeepAnswering)
  #expect(try registry.globeSources.resolve("real") is APIGlobeDataSource)
  #expect(configuration.cloudBase?.absoluteString == "https://fixture.invalid/api/")
  #expect(configuration.apiRoot?.absoluteString == "https://fixture.invalid/api/v1")
  #expect(try registry.splatRenderers.resolve("off") == nil)
  let fake = try #require(try registry.splatRenderers.resolve("fake"))
  fake.start()
  let source = try FakeFrameSource.plane(frameCount: 1)
  fake.ingest(try #require(try await source.next()))
  #expect(fake.coverageFraction > 0)
  fake.stop()
  let snapshot = try await registry.globeSources.resolve("fake").snapshot(
    siteID: FakeGlobeDataSource.siteID)
  #expect(snapshot.pins.count == 1 && snapshot.pins[0].coordinate != nil)
}

@Test func localCapturesExcludeIncompleteAndReadUploadStatus() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let complete = root.appendingPathComponent("Captures/complete")
  let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()

  try FileManager.default.createDirectory(
    at: root.appendingPathComponent("Captures/incomplete"), withIntermediateDirectories: true)
  try FileManager.default.copyItem(at: ios.appendingPathComponent("Fixtures/bundles/yard-small/bundle"), to: complete)
  var state = try UploadState(name: "Yard", totalBytes: 1)
  state.jobID = "fixture-job"
  let upload = root.appendingPathComponent("Uploads/complete")
  try FileManager.default.createDirectory(at: upload, withIntermediateDirectories: true)
  try state.save(to: upload.appendingPathComponent("upload.json"))
  let captures = try LocalCapture.list(at: root.appendingPathComponent("Captures"))
  #expect(captures.count == 1 && captures[0].status == "Uploaded")
}

@Test func sceneConfigurationUsesTheUploadRootAndRoomGrant() throws {
  for suffix in ["", "/api", "/api/v1"] {
    let config = ServiceConfiguration(baseURL: URL(string: "https://fixture.invalid" + suffix))
    #expect(config.sceneRoot?.absoluteString == "https://fixture.invalid/api/v1/scenes")
    #expect(config.acceptsRoom("wss://room.invalid"))
    #expect(!config.acceptsRoom("ws://localhost:7880"))
    #expect(!config.acceptsRoom("https://room.invalid"))
  }
  #expect(ServiceConfiguration(baseURL: URL(string: "http://fixture.invalid")).sceneRoot == nil)
  #if DEBUG
    let local = ServiceConfiguration(baseURL: URL(string: "http://127.0.0.1:8000"))
    #expect(local.acceptsRoom("ws://127.0.0.1:7880"))
    #expect(!local.acceptsRoom("ws://room.invalid"))
  #endif
}
