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
  #expect(source[capture.upperBound...].contains("consumers.3?.offer(frame)"))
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
  let place = try String(
    contentsOf: ios.appendingPathComponent("App/PlaceScreen.swift"), encoding: .utf8)
  // The standalone globe viewer still dismisses itself. The place closes to Places.
  #expect(viewer.contains("viewer.close"))
  let expert = try String(contentsOf: ios.appendingPathComponent("App/ExpertSheet.swift"), encoding: .utf8)
  #expect(expert.contains("viewer.cutaway") && tests.contains("viewer.cutaway"))
  for id in ["place.back", "place.more", "expert.open", "viewer.center"] {
    #expect(place.contains("\"\(id)\"") && tests.contains("\"\(id)\""))
  }
  for id in ["viewer.canvas", "viewer.screen"] {
    #expect(viewer.contains("\"\(id)\"") && tests.contains("\"\(id)\""))
  }
  #expect(viewer.contains("preferredFramesPerSecond = 60"))
  #expect(viewer.contains("SplatTree.open"))
  #expect(!viewer.contains("displayLimit") && !viewer.contains("sortedIndices"))
  let training = try String(contentsOf: ios.appendingPathComponent("App/TrainingModel.swift"), encoding: .utf8)
  #expect(!training.contains("sortedIndices"))
  let renderer = try String(contentsOf: ios.appendingPathComponent(
    "Modules/LiveSplat/Sources/LiveSplat/SavedSplatRenderer.swift"), encoding: .utf8)
  #expect(renderer.contains("os_proc_available_memory()"))
  #expect(renderer.contains("radix.encode") && !renderer.contains("waitUntilCompleted"))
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
  #expect(actions.contains("resetGeometry(in: view)"))
  #expect(actions.contains("processor.setActive(true, enabled: true)"))
  #expect(actions.contains("processor.setStyle(splat: false, coverage: true)"))
}

@Test func releaseCameraExcludesDiagnosticsEvenWithTestFlightTestingEnabled() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let source = try String(contentsOf: app.appendingPathComponent("CameraScreen.swift"), encoding: .utf8)
  // The screen is outside AppSupport. Check the compilation guard around the actual SwiftUI text.
  var debugOnly = false
  for line in source.components(separatedBy: .newlines) {
    switch line.trimmingCharacters(in: .whitespaces) {
    case "#if DEBUG": debugOnly = true
    case "#else", "#endif": debugOnly = false
    default:
      if line.contains("model.perceptionPerformance") || line.contains("model.selectionDiagnostics")
        || line.contains("model.pipelineDiagnostics") || line.contains("camera.perceptionPerformance")
      {
        #expect(debugOnly, "Release camera includes \(line)")
      }
    }
  }
}

@Test func homeDoesNotOpenDeviceEnginesOrDecodeOldMediaBeforeEntry() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let camera = try String(contentsOf: app.appendingPathComponent("CameraScreen.swift"), encoding: .utf8)
  #expect(camera.contains("@State private var openedCamera = false"))
  #expect(camera.contains("if allowed && !needsCameraEntry && !busyArea && !usesArea"))
  #expect(camera.contains("if let directory = model.latestCapture"))
  #expect(!camera.contains("LocalCapture.list("))
  #expect(!camera.contains("var area = AreaCapture()"))
  let lifecycle = try String(contentsOf: app.appendingPathComponent("HexApp.swift"), encoding: .utf8)
  #expect(lifecycle.contains(".receive(on: DispatchQueue.main)"))
  #expect(lifecycle.contains("guard phase == .active"))
}

@Test func modelStopUsesLocalGeometryWithPosterFallbackAndGalleryKeepsFolderReconstruction() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  func read(_ name: String) throws -> String {
    try String(contentsOf: app.appendingPathComponent(name + ".swift"), encoding: .utf8)
  }
  let rebuild = try read("Support/AppleReconstruction")
  #expect(rebuild.contains("PhotogrammetrySession(input: input, configuration: config)"))
  #expect(rebuild.contains("try autoreleasepool"))
  #expect(!rebuild.contains("CVPixelBufferCreate") && !rebuild.contains("PhotogrammetrySample("))
  let camera = try read("ARCameraView")
  #expect(camera.contains("trackCamera(view.session)") && camera.contains("view.session.delegate = nil"))
  let screen = try read("CameraScreen")
  #expect(screen.contains("visible && !building"))
  #expect(screen.contains("AfterStopPreview(capture: capture, state: preview, viewer: viewer,"))
  let preview = try read("AfterStopPreview")
  #expect(preview.contains("busy: ModelQueue.shared.active != nil"))
  #expect(preview.contains("AfterStop.cover(surface: local?.surface"))
  let poster = try read("Support/CapturePreview")
  #expect(poster.contains("still_00000000.jpg") && preview.contains("Image(uiImage: thumbnail)"))
  #expect(screen.contains("CapturePreview.image(directory: directory)"))
  #expect(screen.contains("thumbnailDirectory == directory"))
  let gallery = try read("HomeScreen")
  #expect(gallery.contains("ScanPlace.grouped(next)"))
  let place = try read("PlaceScreen")
  #expect(place.contains("ScanViewer(capture: capture.local, source: source(capture), placeViewer: viewer, place: models)"))
  #expect(place.contains("if ModelQueue.shared.active != nil { CaptureThumbnail("))
  #expect(!gallery.contains("capture.viewer") && !gallery.contains("CaptureDetailScreen"))
  let tiles = try read("PlacesGallery")
  #expect(!tiles.contains("ScanViewer(") && tiles.contains("Image(uiImage: picture)"))
  #expect(tiles.contains("ModelQueue.shared.active == nil") && tiles.contains("GalleryPreviews.shared.picture"))
  #expect(tiles.contains("GalleryRequest.ordered") && tiles.contains("else if visible {"))
  let renderer = try read("GalleryRenderer")
  #expect(renderer.contains("ScanMeshRenderer(device: device, viewer: true)"))
  #expect(renderer.contains("command.waitUntilCompleted()") && !renderer.contains("MTKView"))
  #expect(tiles.contains("CaptureThumbnail(video: latest.video"))
  #expect(tiles.contains("onScrollVisibilityChange") && !tiles.contains("places.prefix(4)"))
  #expect(gallery.contains("RoomThumbnail()") && tiles.contains(#"Image("EmptyRoom")"#))
  #expect(gallery.contains("storage = PlaceStatus.storage(bytes)"))
  #expect(try read("PlaceDock").contains("still.picture.caption(now:"))
  #expect(try read("ExpertSheet").contains("if let kind = active.typeLabel"))
  #expect(place.contains("if lineData.hasActivity"))
  #expect(try read("ActivityCanvas").contains("status.title(date: Date(timeIntervalSince1970: visit.start))"))
  #expect(gallery.contains(#".accessibilityLabel("On-phone model")"#))
  #expect(try read("Support/CapturePreview").contains("CGImageSourceCreateThumbnailAtIndex"))
}

@Test func scanHereCanReclaimAnAlreadyOpenedCameraFromARebuild() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let camera = try String(contentsOf: app.appendingPathComponent("CameraScreen.swift"), encoding: .utf8)
  let pending = try #require(camera.range(of: "if model.scanRequested && ("))
  let condition = camera[pending.upperBound...].prefix { $0 != ")" }
  #expect(condition.contains("building"))
  #expect(camera.contains("if ready && visible && model.scanRequested"))
}

@Test func openingAPlaceNeverOverridesTheSelectedLayerForWallCuts() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let viewer = try String(contentsOf: app.appendingPathComponent("ScanViewer.swift"), encoding: .utf8)
  #expect(!viewer.contains("controls.select(.mesh)"))
  #expect(viewer.contains("layer.needsMesh(cloudFormat: source?.format)"))
  #expect(viewer.contains("scene = cloud"))
  #expect(viewer.contains("alignedRoom: frame.aligned ? room : nil"))
  #expect(viewer.contains("textured?.walls.canCut"))
  #expect(viewer.contains("material.cullMode = .back"))
  #expect(viewer.contains("material.isDoubleSided = faces == .doubleSided"))
  #expect(viewer.contains("var faces: TexturedWalls.Faces? = nil"))
  #expect(viewer.contains("faces: placeViewer.map"))
  #expect(viewer.contains("TexturedModel(local.scene, kind: .phoneUSDZ)"))
  #expect(viewer.contains("TexturedModel(model, kind: .cloudGLB)"))
  let change = try #require(viewer.range(of: "if let faces, view.scene !== scene || appliedFaces != faces"))
  let camera = try #require(viewer[change.upperBound...].range(of: "if view.scene !== scene {"))
  let materials = viewer[change.upperBound..<camera.lowerBound]
  #expect(!materials.contains("orbit =") && !materials.contains("view.scene ="))
  #expect(materials.contains("for material in geometry.materials"))
  let afterStop = try String(contentsOf: app.appendingPathComponent("AfterStopPreview.swift"), encoding: .utf8)
  let preview = try #require(afterStop.range(of: "TexturedView(scene: model"))
  #expect(!afterStop[preview.upperBound...].prefix(while: { $0 != ")" }).contains("faces:"))
}

@Test func galleryRetriesOnlyMissingPicturesWhenRecoveryFinishes() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let gallery = try String(contentsOf: app.appendingPathComponent("PlacesGallery.swift"), encoding: .utf8)
  let key = try #require(gallery.range(of: "let requests = PreviewLoad("))
  let task = try #require(gallery.range(of: ".task(id: requests,"))
  #expect(gallery[key.upperBound..<task.lowerBound].contains("revision: CaptureUploadQueue.shared.uploadRevision"))
  #expect(gallery[task.upperBound...].contains("for request in requests.rooms where pictures[request] == nil"))
}
