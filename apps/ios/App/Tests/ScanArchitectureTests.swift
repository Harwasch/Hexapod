import Foundation
import Testing

@Test func scanDelegateDoesNotRunOnMainQueueOrConvertPixels() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let source = try String(
    contentsOf: app.appendingPathComponent("ARCameraView.swift"), encoding: .utf8)
  #expect(!source.contains("delegateQueue = .main"))
  let actions = try String(
    contentsOf: app.appendingPathComponent("CameraActions.swift"), encoding: .utf8)
  #expect(!actions.contains("recorder.append(frame)"))
  #expect(!actions.contains("try renderer.ingest(frame"))
}

@Test func meshCannotTakePriorityOverCaptureOrDowngradeFourKFirst() throws {
  let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
  func read(_ name: String) throws -> String {
    try String(contentsOf: ios.appendingPathComponent(name), encoding: .utf8)
  }
  let source = try read("App/ARCameraView.swift")
  #expect(source.contains("supportsSceneReconstruction(.meshWithClassification)"))
  #expect(source.contains("configuration.frameSemantics = [.sceneDepth, .smoothedSceneDepth]"))
  #expect(source.contains("meshRejected = true"))
  #expect(source.contains("view.session.run(configuration(fourK: true)"))
  let capture = try #require(source.range(of: "ingress.offer(frame)"))
  #expect(source[capture.upperBound...].contains("offer(frame, sharpness:"))
  #expect(!source.contains("frame.anchors"))
  let tests = try read("UITests/HexUITests.swift")
  #expect(tests.contains("visible(\"scan.mesh\")"))
  #expect(tests.contains("screenshot(\"Mesh coverage\")"))
}
