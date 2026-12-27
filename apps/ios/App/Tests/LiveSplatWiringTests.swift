import Foundation
import LiveSplat
import Perception
import Router
import Testing
import Voice

@testable import AppSupport

@Test @MainActor func liveSplatDefaultsToMeshAndSwitchesWithoutReplacingRenderer() throws {
  let suite = "hex.splat.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: suite))
  defer { defaults.removePersistentDomain(forName: suite) }
  let preference = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  let registry = PieceRegistry(defaults: defaults, liveSplatPreference: preference)
  useOfflineCameraProviders(registry)
  let renderer = try #require(
    try registry.makeCamera(useTestChoices: true).liveSplat as? DefaultLiveSplatRenderer)
  #expect(renderer.preference === registry.liveSplatPreference)
  #expect(renderer.preference === preference)
  renderer.start()
  defer { renderer.stop() }
  #expect(!preference.previewEnabled)
  #expect(renderer.status == .coverageOnly)
  #expect(try registry.splatRenderers.resolve("real") === renderer)
  preference.previewEnabled = true
  #expect(renderer.status == .scanPreview)
}

@Test @MainActor func debugSplatOverridesWinOverUserPreference() throws {
  let suite = "hex.splat.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: suite))
  defer { defaults.removePersistentDomain(forName: suite) }
  let preference = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  let registry = PieceRegistry(defaults: defaults, liveSplatPreference: preference)
  useOfflineCameraProviders(registry)
  for enabled in [false, true] {
    preference.previewEnabled = enabled
    registry.choose("off", for: "liveSplat")
    #expect(try registry.makeCamera(useTestChoices: true).liveSplat == nil)
    registry.choose("fake", for: "liveSplat")
    let fake = try #require(
      try registry.makeCamera(useTestChoices: true).liveSplat as? FakeLiveSplat)
    fake.start()
    #expect(fake.status == .scanPreview)
    preference.previewEnabled.toggle()
    #expect(fake.status == .scanPreview)
    fake.stop()
  }
}

@Test @MainActor func productionRegistriesShareLiveSplatPreference() throws {
  let first = PieceRegistry()
  let second = PieceRegistry()
  #expect(first.liveSplatPreference === LiveSplatPreference.shared)
  #expect(first.liveSplatPreference === second.liveSplatPreference)
}

@MainActor private func useOfflineCameraProviders(_ registry: PieceRegistry) {
  registry.voice.register("real") { FakeVoice() }
  registry.planner.register("real") { RulePlanner() }
  registry.perception.register("real") { FakePerception() }
}

@Test @MainActor func previewChoicesPersistIndependentlyAndSeedAnisotropicReference() async throws {
  let domain = "hex.preview.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: domain))
  defer { defaults.removePersistentDomain(forName: domain) }
  let preference = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  #expect(
    preference.previewStyle == .discs && !preference.previewEnabled)
  preference.previewEnabled = true
  #expect(preference.previewStyle == .splat)
  let restored = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  #expect(restored.previewStyle == .splat)
  #expect(restored.previewEnabled)
  let renderer = DefaultLiveSplatRenderer(preference: preference)
  renderer.start()
  let source = try FakeFrameSource.plane(frameCount: 2)
  renderer.ingest(try #require(await source.next()))
  let g = try #require(renderer.splats.first)
  #expect(g.covariance[2, 2] < g.covariance[0, 0])
  #expect(renderer.status == .scanPreview)
  preference.previewStyle = .discs
  renderer.ingest(try #require(await source.next()))
  let disc = try #require(renderer.splats.first)
  #expect(disc.covariance[2, 2] == disc.covariance[0, 0])
  renderer.stop()
}

@Test @MainActor func coverageToggleUsesSharedPersistedPreferenceWithoutReplacingCameraRenderer()
  throws
{
  let suite = "hex.coverage.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: suite))
  defer { defaults.removePersistentDomain(forName: suite) }
  let preference = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  let registry = PieceRegistry(defaults: defaults, liveSplatPreference: preference)
  let renderer = try #require(
    try registry.splatRenderers.resolve("real") as? DefaultLiveSplatRenderer)
  preference.previewEnabled = true
  // On by default: the coverage cue is what a new scanner should see without opening Settings.
  #expect(renderer.preference.coverageColoursEnabled)
  renderer.start()
  preference.coverageColoursEnabled = false
  let restored = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  #expect(!restored.coverageColoursEnabled && !renderer.preference.coverageColoursEnabled)
  preference.coverageColoursEnabled = true
  #expect(restored.coverageColoursEnabled && renderer.preference.coverageColoursEnabled)
  #expect(restored.previewEnabled && restored.previewStyle == .splat)
  #expect(try registry.splatRenderers.resolve("real") === renderer)
  #expect(renderer.status == .scanPreview)
  preference.coverageColoursEnabled = false
  #expect(!restored.coverageColoursEnabled)
  renderer.stop()
}

@Test @MainActor func fixturePreviewSkipsTrackingPrerollAndSeedsOneStaticFrame() async throws {
  let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
  let directory = ios.appendingPathComponent("Fixtures/bundles/yard-small/bundle")
  let suite = "hex.static-preview.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: suite))
  defer { defaults.removePersistentDomain(forName: suite) }
  let preference = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  let renderer = DefaultLiveSplatRenderer(preference: preference)
  renderer.start()
  defer { renderer.stop() }
  try await FixtureSplatPreview.seed(renderer: renderer, directory: directory)
  #expect(!renderer.splats.isEmpty)
  #expect(renderer.latestFrame != nil)
  #expect(renderer.latestFrame?.timestamp == 1.0 / 6.0)
  let guidance = FixtureSplatPreview.guidance(renderer: renderer)
  #expect(guidance.tip != nil)
  #expect(guidance.completedSectors == 0)
}

@Test @MainActor func fixtureCameraSourceFinishesAfterOneTrackedSnapshot() async throws {
  let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
  let source = FixtureCaptureSource(
    directory: ios.appendingPathComponent("Fixtures/bundles/yard-small"), singleFrame: true)
  var snapshots = 0
  for try await _ in source.frames() { snapshots += 1 }
  #expect(snapshots == 1)
}
