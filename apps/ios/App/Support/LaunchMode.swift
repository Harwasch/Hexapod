import Foundation

/// One DEBUG-only launch switch, shared by provider selection and quiet rendering.
struct LaunchMode: Equatable, Sendable {
  static let current: LaunchMode = {
    #if DEBUG
      LaunchMode(arguments: ProcessInfo.processInfo.arguments)
    #else
      LaunchMode(arguments: [])
    #endif
  }()

  let fixtureName: String?
  let resetCaptures: Bool
  let emptyGlobe: Bool
  let reconnecting, showPlace, showBuild: Bool
  var fixtureSeconds: Int {
    guard usesFixtureProviders else { return 0 }
    return reconnecting ? 77 : 42
  }
  var isUITest: Bool { fixtureName != nil }
  // The provider-defaults flow needs quiet rendering while resolving real providers.
  var usesFixtureProviders: Bool { fixtureName == "yard-small" }

  init(arguments: [String]) {
    if let index = arguments.firstIndex(of: "-uiTestFixture"),
      arguments.indices.contains(index + 1), !arguments[index + 1].isEmpty,
      !arguments[index + 1].hasPrefix("-")
    {
      fixtureName = arguments[index + 1]
    } else {
      fixtureName = nil
    }
    let yard = fixtureName == "yard-small"
    reconnecting = yard && arguments.contains("-uiTestReconnecting")
    showPlace = yard && arguments.contains("-uiTestPlace")
    showBuild = yard && arguments.contains("-uiTestBuilding")
    resetCaptures = fixtureName != nil && arguments.contains("-uiTestResetCaptures")
    emptyGlobe = fixtureName != nil && arguments.contains("-uiTestGlobeEmpty")
  }

  var homes: RecordingHomes {
    let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
      ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support")
    return RecordingHomes(support: isUITest ? support.appendingPathComponent("UITest") : support)
  }

  var captureRoot: URL {
    if isUITest { return homes.support.appendingPathComponent("Captures") }
    do { return try homes.root(for: AccountKeeper.shared.session) }
    catch {
      // A locked or full device must never fall through to another person's folder.
      return homes.support.appendingPathComponent("Accounts/" + AccountKeeper.shared.scope + "/Captures")
    }
  }

  /// The harness may reset its isolated inventory; ordinary captures are never removed.
  func prepareCaptureStorage() throws {
    guard resetCaptures else { return }
    let root = captureRoot.deletingLastPathComponent()
    if FileManager.default.fileExists(atPath: root.path) {
      try FileManager.default.removeItem(at: root)
    }
  }

  /// UI tests stop time; ordinary recording continues to use wall time.
  func date(at now: Date = Date()) -> Date {
    isUITest ? Date(timeIntervalSince1970: 1_767_225_600) : now
  }

  /// All HTTP-facing app entry points use this client before constructing a transport.
  var captureAPI: (any FixtureCaptureServing)? {
    #if DEBUG
      isUITest ? InProcessFixtureCaptureAPI.shared : nil
    #else
      nil
    #endif
  }

  var previewDirectory: URL? {
    guard isUITest else { return nil }
    return Bundle.main.url(
      forResource: "yard-small", withExtension: nil, subdirectory: "UITestFixtures")?
      .appendingPathComponent("bundle")
  }
}
