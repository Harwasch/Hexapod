import Foundation
import Testing
import Upload
@testable import AppSupport

@Test func refreshIsAskedForWhileAnUploadCanStillProgress() throws {
  let running = try UploadState(name: "Office", totalBytes: 716_000_000)
  var stored = running
  stored.storedInCloud = true
  var failed = running
  failed.lastError = "Upload failed"
  #expect(UploadRefresh.needed([running]))
  #expect(UploadRefresh.needed([stored, running]))
  #expect(!UploadRefresh.needed([stored, failed]))
  #expect(!UploadRefresh.needed([UploadState]()))
}

/// Registration requires the permitted identifier and a launch-time handler.
@Test func refreshIdentifierIsPermittedAndRegisteredAtLaunch() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let project = try String(
    contentsOf: app.deletingLastPathComponent().appendingPathComponent("project.yml"), encoding: .utf8)
  #expect(project.contains("        UIBackgroundModes:\n          - processing\n"))
  #expect(project.contains(
    "        BGTaskSchedulerPermittedIdentifiers:\n          - \(UploadRefresh.identifier)\n"))
  let hex = try String(contentsOf: app.appendingPathComponent("HexApp.swift"), encoding: .utf8)
  #expect(hex.contains("@UIApplicationDelegateAdaptor(UploadLifecycle.self)"))
  #expect(hex.contains("didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil"))
  let launch = try #require(hex.range(of: "didFinishLaunchingWithOptions"))
  let body = hex[launch.upperBound...].prefix(200)
  #expect(body.contains("UploadRefresh.register()"))
  #expect(hex.contains("if phase == .background, !LaunchMode.current.isUITest,"))
}
