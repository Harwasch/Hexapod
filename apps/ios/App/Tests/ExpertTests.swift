import Foundation
import LiveSplat
import Testing
@testable import AppSupport

@Test func expertMeasuresMetresAndPlanAreaWithoutInventingPoints() {
  var m = MeshMeasure()
  m.add(SIMD3(.nan, 0, 0))
  #expect(m.points.isEmpty && m.value == nil)
  m.add(.zero)
  m.add(SIMD3(3, 4, 0))
  #expect(m.value == 5 && m.text == "5.00 m")
  m.add(SIMD3(1, 5, 2))
  #expect(m.points.count == 1 && m.value == nil)
  m.choose(.height)
  #expect(m.points.isEmpty)
  m.add(SIMD3(1, 5, 2))
  m.add(SIMD3(20, -1, 9))
  #expect(m.value == 6)
  m.choose(.area)
  let floor: [SIMD3<Float>] = [SIMD3(10, 1, 4), SIMD3(10, 2, 8), SIMD3(13, 0, 8), SIMD3(13, 3, 4)]
  for point in floor { m.add(point) }
  #expect(m.value == 12 && m.text == "12.00 m²")
  m.undo()
  #expect(m.value == 6)
  m.undo()
  #expect(m.value == nil)
  m.clear()
  m.undo()
  for point in floor.reversed() { m.add(point) }
  #expect(m.value == 12)
}

@Test func expertPicksOnlyTheVisibleMeshInTheRecordedFrame() throws {
  let mesh = ScanMesh(vertices: [.zero, SIMD3(2, 0, 0), SIMD3(0, 0, 2)],
    faces: [.init(SIMD3(0, 1, 2), classification: 2)])
  let eye = SIMD3<Float>(0.5, 1, 0.5)
  let hit = try #require(mesh.hit(eye: eye, ray: SIMD3(0, -1, 0), cuts: []))
  #expect(hit == SIMD3(0.5, 0, 0.5))
  #expect(mesh.hit(eye: eye, ray: SIMD3(0, 1, 0), cuts: []) == nil)
  var orbit = SplatOrbit()
  ViewAxis.top.apply(to: &orbit)
  #expect(orbit.pitch == .pi / 2 && orbit.yaw == 0)
  ViewAxis.side.apply(to: &orbit)
  #expect(orbit.pitch == 0 && orbit.yaw == .pi / 2)
  ViewAxis.front.apply(to: &orbit)
  #expect(orbit.pitch == 0 && orbit.yaw == 0)
}

@Test func expertDoesNotOfferEmptySectionsOrMissingFiles() throws {
  #expect(ExpertTab.available(view: false, mesh: false, time: false, events: false, camera: false,
    scan: false, improve: true, export: false).isEmpty)
  #expect(ExpertTab.available(view: true, mesh: true, time: true, events: false, camera: false,
    scan: true, improve: false, export: true) == [.view, .measure, .time, .scan, .export])
  #expect(ExpertTab.available(view: true, mesh: true, time: true, events: true, camera: true,
    scan: true, improve: true, export: true) == ExpertTab.allCases)
  #expect(ExpertTab.height(800, full: false) == 316)
  #expect(ExpertTab.height(800, full: true) == 736)
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: folder) }
  let file = folder.appendingPathComponent("room.ply")
  let link = folder.appendingPathComponent("another.ply")
  try Data().write(to: file)
  #expect(ExpertFiles.existing([file, folder, link]).isEmpty)
  try Data([1]).write(to: file)
  try FileManager.default.createSymbolicLink(at: link, withDestinationURL: file)
  #expect(ExpertFiles.existing([link, file, file, folder]) == [file])
}

@Test @MainActor func expertSwitchesToolsAndKeepsOnePanel() {
  let viewer = PlaceViewer()
  viewer.bind(capture: "first")
  viewer.choices = [.mesh, .cloud]
  viewer.tool(.measure)
  #expect(viewer.choice == .mesh)
  viewer.picked(SIMD3(1, 2, 3))
  viewer.tool(.improve)
  #expect(viewer.markers.isEmpty)
  viewer.picked(SIMD3(4, 5, 6))
  #expect(viewer.markers == [SIMD3(4, 5, 6)])
  viewer.tool(nil)
  #expect(viewer.markers.isEmpty)
  viewer.tool(.measure)
  #expect(viewer.markers == [SIMD3(1, 2, 3)])
  viewer.bind(capture: "first")
  #expect(viewer.measurement.points.count == 1 && viewer.area != nil)
  viewer.bind(capture: "second")
  #expect(viewer.measurement.points.isEmpty && viewer.area == nil)
  viewer.orient(.top)
  #expect(viewer.moved && viewer.axis == .top)
  viewer.centre()
  #expect(!viewer.moved && viewer.axis == nil)
  var route = PlaceRoute()
  route.restoreExpert(enabled: false)
  #expect(route.panel == nil)
  route.restoreExpert(enabled: true)
  #expect(route.panel == .expert && !route.sheetOpen)
  route.panel = .more
  route.restoreExpert(enabled: true)
  #expect(route.sheetOpen && route.panel == .more)
  route.panel = .expert
  route.dismissSheet()
  #expect(route.panel == .expert)
  route.closePanel()
  #expect(route.panel == nil)
}

@Test func expertNeedsAReadyBuildAndAnAreaQuote() {
  let scene = UUID()
  let quote = ImproveOption(id: "area", label: "Area", usd: [1, 2], minutes: 8, needsFocus: true)
  let scan = UUID().uuidString
  func offer(_ step: String, _ options: [ImproveOption], running: Bool = false) -> ExpertOffer? {
    let active = ScanProgress.Step(step: "meshing", fraction: 0.7, failedStep: nil, error: nil)
    let status = ScanProgress(step: step, fraction: nil, failedStep: nil, error: nil, improve: running ? active : nil)
    return ExpertOffer(scene: scene, scan: scan, progress: status, options: options)
  }
  #expect(offer("meshing", [quote]) == nil)
  #expect(offer("ready", []) == nil)
  #expect(offer("ready", [quote], running: true) == nil)
  #expect(offer("ready", [quote])?.options == [quote])
}

@Test func expertResetOnlyClearsTheFixturePreferenceOnRequest() throws {
  let name = UUID().uuidString
  let defaults = try #require(UserDefaults(suiteName: name))
  defer { defaults.removePersistentDomain(forName: name) }
  defaults.set(true, forKey: "place.expert")
  defaults.set(true, forKey: "testing.expert")
  let flags = ["-uiTestFixture", "yard-small"]
  ExpertTab.resetForTesting(LaunchMode(arguments: flags), defaults: defaults)
  #expect(defaults.bool(forKey: "testing.expert"))
  ExpertTab.resetForTesting(LaunchMode(arguments: flags + ["-uiTestResetCaptures"]), defaults: defaults)
  #expect(!defaults.bool(forKey: "testing.expert"))
  #expect(defaults.bool(forKey: "place.expert"))
}
