import Foundation
import Testing

@testable import LiveSplat

#if canImport(Combine)
  import Combine

  @Test(.tags(.appleOnly)) @MainActor func preferencePublishesThroughObservableObjectBeforeChanging() {
    func publisher<Object: ObservableObject>(_ object: Object) -> Object.ObjectWillChangePublisher {
      object.objectWillChange
    }
    let preference = LiveSplatPreference(store: MemoryPreferenceStore())
    var previousValues: [Bool] = []
    let subscription = publisher(preference).sink {
      previousValues.append(preference.previewEnabled)
    }
    preference.previewEnabled = true
    preference.previewEnabled = true
    preference.previewEnabled = false
    #expect(previousValues == [false, true])
    withExtendedLifetime(subscription) {}
  }
#endif

@MainActor private final class MemoryPreferenceStore: LiveSplatPreferenceStore {
  var values: [String: Bool] = [:]
  func bool(forKey key: String) -> Bool? { values[key] }
  func set(_ value: Bool, forKey key: String) { values[key] = value }
}

@Test @MainActor func previewIsOffByDefaultAndPreferenceRoundTrips() {
  let store = MemoryPreferenceStore()
  let preference = LiveSplatPreference(store: store)
  #expect(!preference.previewEnabled)
  preference.previewEnabled = true
  #expect(LiveSplatConfiguration().mode == .scanPreview)
  let renderer = DefaultLiveSplatRenderer(preference: preference)
  renderer.start()
  #expect(renderer.status == .scanPreview)
  preference.previewEnabled = false
  #expect(store.values["hex.liveSplat.training"] == false)
  #expect(!LiveSplatPreference(store: store).previewEnabled)
  preference.previewEnabled = true
  #expect(LiveSplatPreference(store: store).previewEnabled)
}

@Test @MainActor func preferenceSwitchesRunningRendererWithoutResettingScan() async throws {
  let preference = LiveSplatPreference(store: MemoryPreferenceStore())
  preference.previewEnabled = true
  let renderer = DefaultLiveSplatRenderer(preference: preference)
  renderer.start()
  let source = try FakeFrameSource.plane()
  renderer.ingest(try #require(await source.next()))
  let session = renderer.sessionGeneration
  let splats = renderer.splats
  preference.previewEnabled = false
  #expect(renderer.status == .coverageOnly)
  #expect(renderer.status == .coverageOnly)
  preference.previewEnabled = true
  #expect(renderer.status == .scanPreview)
  #expect(renderer.sessionGeneration == session)
  #expect(renderer.splats.count == splats.count)
  #expect(renderer.latestFrame != nil)
  renderer.stop()
  preference.previewEnabled = false
  #expect(renderer.status == .stopped)
  renderer.start()
  #expect(renderer.status == .coverageOnly)
}

@Test @MainActor func fakeHonoursPreferenceAtStartAndWhileRunning() {
  let preference = LiveSplatPreference(store: MemoryPreferenceStore())
  preference.previewEnabled = true
  let fake = FakeLiveSplat(preference: preference)
  fake.start()
  #expect(fake.status == .scanPreview)
  preference.previewEnabled = false
  #expect(fake.status == .coverageOnly)
  fake.stop()
  preference.previewEnabled = true
  #expect(fake.status == .stopped)
  fake.start()
  #expect(fake.status == .scanPreview)
}

@Test @MainActor func preferencePersistsThroughUserDefaultsStore() throws {
  let domain = "LiveSplatTests.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: domain))
  defer { defaults.removePersistentDomain(forName: domain) }
  let preference = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  #expect(!preference.previewEnabled)
  preference.previewEnabled = true
  preference.previewEnabled = false
  let restored = LiveSplatPreference(store: UserDefaultsLiveSplatStore(defaults: defaults))
  #expect(!restored.previewEnabled)
  restored.previewEnabled = true
  #expect(preference.previewEnabled)
}

@Test @MainActor func coverageOnlyConfigurationRemainsPreviewWhenPreferenceIsOn() {
  let preference = LiveSplatPreference(store: MemoryPreferenceStore())
  preference.previewEnabled = true
  var configuration = LiveSplatConfiguration()
  configuration.mode = .coverageOnly
  let renderer = DefaultLiveSplatRenderer(configuration: configuration, preference: preference)
  renderer.start()
  #expect(renderer.status == .coverageOnly)
  #expect(renderer.status == .coverageOnly)
  #expect(preference.previewEnabled)
}

@Test @MainActor func coveragePreferencePersistsIndependentlyAndKeepsActiveScan() async throws {
  let store = MemoryPreferenceStore()
  let preference = LiveSplatPreference(store: store)
  #expect(preference.coverageColoursEnabled)
  preference.previewEnabled = true
  let renderer = DefaultLiveSplatRenderer(preference: preference)
  renderer.start()
  let source = try FakeFrameSource.plane()
  renderer.ingest(try #require(await source.next()))
  let generation = renderer.sessionGeneration
  let count = renderer.splats.count
  preference.coverageColoursEnabled = false
  #expect(!LiveSplatPreference(store: store).coverageColoursEnabled)
  preference.coverageColoursEnabled = true
  #expect(LiveSplatPreference(store: store).coverageColoursEnabled)
  #expect(
    preference.previewEnabled && preference.previewStyle == .splat)
  #expect(renderer.sessionGeneration == generation && renderer.splats.count == count)
  preference.previewEnabled = false
  #expect(preference.coverageColoursEnabled && renderer.status == .coverageOnly)
  renderer.stop()
}

@Test @MainActor func stalePreferencesDoNotDisableNewColoursOrChangePreview() {
  let store = MemoryPreferenceStore()
  store.values["hex.liveSplat.coverageHairs"] = false
  store.values["hex.liveSplat.inset"] = true
  let preference = LiveSplatPreference(store: store)
  #expect(preference.coverageColoursEnabled && preference.previewStyle == .discs)
  preference.coverageColoursEnabled = false
  #expect(!LiveSplatPreference(store: store).coverageColoursEnabled)
  #expect(store.values["hex.liveSplat.inset"] == true)
}

@Test @MainActor func liveOptInSelectsGaussiansUnlessTheUserChoseDiscs() {
  let store = MemoryPreferenceStore()
  let preference = LiveSplatPreference(store: store)
  preference.previewEnabled = true
  #expect(preference.previewStyle == .splat)
  preference.previewStyle = .discs
  preference.previewEnabled = false
  preference.previewEnabled = true
  let restored = LiveSplatPreference(store: store)
  #expect(restored.previewEnabled && restored.previewStyle == .discs)
}
