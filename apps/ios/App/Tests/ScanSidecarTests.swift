import Foundation
import LiveSplat
import Testing
@testable import AppSupport

@Test func classifiedMeshAndLogStayOutsideUploadInventory() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let bundle = root.appendingPathComponent("Captures/test")
  try FileManager.default.createDirectory(at: bundle, withIntermediateDirectories: true)
  let files = ScanSidecars(capture: bundle)
  var mesh = ScanMesh(vertices: [.zero, SIMD3(1,0,0), SIMD3(0,1,0)],
    faces: [.init(SIMD3(0,1,2), classification: 1)])
  mesh.append(mesh)
  var coverage = MeshCoverage()
  coverage.observe(point: .zero, normal: SIMD3(0,0,1), camera: SIMD3(0,0,2),
    time: 1, blurPixels: 0)
  coverage.observe(point: .zero, normal: SIMD3(0,0,1), camera: SIMD3(0.7,0.1,1),
    time: 2, blurPixels: 0)
  try files.save(mesh, coverage: coverage)
  try Data([1]).write(to: files.splatCache)
  #expect(try FileManager.default.contentsOfDirectory(atPath: bundle.path).isEmpty)
  let bytes = try Data(contentsOf: files.meshURL)
  let restored = try ScanMesh(data: bytes)
  #expect(restored.vertices == mesh.vertices)
  #expect(restored.faces.last?.indices == SIMD3(3,4,5))
  #expect(restored.faces.last?.classification == 1)
  #expect(throws: LiveSplatError.self) { try ScanMesh(data: bytes.dropLast()) }
  var invalid = bytes
  invalid[bytes.count-2] = 255
  #expect(throws: LiveSplatError.self) { try ScanMesh(data: invalid) }
  let row = try #require(JSONSerialization.jsonObject(with: Data(contentsOf: files.logURL)) as? [String: Any])
  #expect(row["binWeights"] as? [Double] == [0.5, 1, 0, 0, 0, 0, 0])
  #expect(row["normal"] as? [Int] == [0,0,1])
  #expect(row["key"] as? [Int] == [0,0,0])
  #expect(row["filledBins"] as? Int == 0b11)
  try files.remove()
  #expect(!FileManager.default.fileExists(atPath: files.directory.path))
}

@Test func viewerUsesPublishedCaptureAndNeverConnectsDuringFixtures() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let capture = LocalCapture(directory: root.appendingPathComponent("Captures/test"), upload: nil)
  let base = URL(string: "https://example.invalid/api/v1")
  #expect(ViewerSource(capture: capture, api: base, remote: nil, fixture: false) == nil)
  let id = UUID()
  try CloudSplatRecord(siteID: UUID(), scanID: id).save(for: capture)
  #expect(ViewerSource(capture: capture, api: base, remote: nil, fixture: true) == nil)
  let source = try #require(ViewerSource(capture: capture, api: base, remote: nil, fixture: false))
  #expect(source.download.path == "/api/v1/captures/\(id.uuidString)/splat.ply")
}

@Test func removingLinkedPreviewLeavesPublishedModelMeshIntact() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let bundle = root.appendingPathComponent("Captures/test")
  try FileManager.default.createDirectory(at: bundle, withIntermediateDirectories: true)
  let original = bundle.appendingPathComponent("mesh.ply")
  let files = ScanSidecars(capture: bundle)
  let mesh = ScanMesh(vertices: [.zero, SIMD3(1,0,0), SIMD3(0,1,0)],
    faces: [.init(SIMD3(0,1,2), classification: 1)])
  try files.save(mesh, coverage: MeshCoverage(), original: original)
  #expect(try Data(contentsOf: files.meshURL) == mesh.encoded())
  try files.remove()
  #expect(try Data(contentsOf: original) == mesh.encoded())
}
