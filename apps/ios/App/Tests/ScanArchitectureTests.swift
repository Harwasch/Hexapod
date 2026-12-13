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

@Test func viewerHasNativeControlsAndWaitsForRenderedScreenshots() throws {
  let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
  let viewer = try String(
    contentsOf: ios.appendingPathComponent("App/ScanViewer.swift"), encoding: .utf8)
  let tests = try String(
    contentsOf: ios.appendingPathComponent("UITests/HexUITests.swift"), encoding: .utf8)
  for id in ["viewer.canvas", "viewer.cutaway", "viewer.close", "viewer.screen"] {
    #expect(viewer.contains("\"\(id)\"") && tests.contains("\"\(id)\""))
  }
  #expect(viewer.contains("preferredFramesPerSecond = 60"))
  #expect(viewer.contains("SplatSortPolicy.shouldSort"))
  #expect(viewer.contains("minimumNumberOfTouches = 2"))
  #expect(viewer.contains("UIPinchGestureRecognizer"))
  #expect(viewer.contains("numberOfTapsRequired = 2"))
  #expect(tests.contains("screenshot(\"LiDAR mesh\")"))
  #expect(tests.contains("screenshot(\"Dollhouse\")"))
  #expect(tests.contains("canvas.doubleTap()"))
}

@Test func consecutiveScansResetOldAnchorsAndFallbackActuallyDraws() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let actions = try String(contentsOf: app.appendingPathComponent("CameraActions.swift"), encoding: .utf8)
  let session = try String(contentsOf: app.appendingPathComponent("ARCameraView.swift"), encoding: .utf8)
  #expect(session.contains(".resetSceneReconstruction"))
  #expect(actions.contains("setReconstruction(true, in: view)"))
  #expect(actions.contains("processor.setActive(true, enabled: true)"))
  #expect(actions.contains("processor.setStyle(splat: false, coverage: true)"))
}
