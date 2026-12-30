import Foundation
import Testing

@testable import LiveSplat

@Suite struct CoverageColourTests {
  @Test func neutralVeilFadesSmoothlyToExactCameraColour() {
    let camera = SIMD3<Float>(0.8, 0.25, 0.1)
    let grey = CoverageAppearance.colour(camera, opacity: 1)
    #expect(grey.x == grey.y && grey.y == grey.z)
    var previous: Float = 1
    for i in 0...100 {
      let age = Float(i) * CoverageAppearance.fadeSeconds / 100
      let opacity = CoverageAppearance.opacity(age: age)
      #expect(opacity <= previous && previous - opacity < 0.02)
      previous = opacity
    }
    #expect(previous == 0)
    #expect(CoverageAppearance.colour(camera, opacity: previous) == camera)
  }

  @Test func shaderReadsSwiftConstantsAndUsesTheSameFade() throws {
    let style = CoverageUniforms(time: 101, origin: 100, slotCount: 16)
    #expect(MemoryLayout<CoverageUniforms>.stride == 32)
    #expect(style.timing == SIMD4(1, CoverageAppearance.fadeSeconds, 1 / ScanCoverage.cellMetres, ScanDepth.maximumDepth))
    #expect(style.grid == SIMD4(15, 73856093, 19349663, 83492791))
    func source(_ name: String) throws -> String {
      try String(contentsOf: sourceRoot.appendingPathComponent(name), encoding: .utf8)
    }
    let shader = try source("Shaders/ScanMesh.metal")
    #expect(shader.contains("struct CoverageUniforms { float4 timing; uint4 grid; };"))
    #expect(shader.contains("d <= style.timing.w"))
    #expect(shader.contains("floor(world * style.timing.z)"))
    #expect(shader.contains("as_type<uint3>(key) * style.grid.yzw"))
    #expect(shader.contains("slot = (slot + 1) & style.grid.x"))
    #expect(shader.contains("style.timing.x - as_type<float>(entry.w)"))
    #expect(shader.contains("saturate(age / style.timing.y)"))
    #expect(shader.contains("return 1 - t * t * (3 - 2 * t);"))
    #expect(shader.contains("scanVeil(background, need, style.luma, style.screen.z > 0)"))
    #expect(try source("Shaders/ScanRGB.h").contains("dot(camera.rgb, luma.xyz) * luma.w"))
    for renderer in ["ScanMeshRenderer.swift", "MetalPreview.swift"] {
      #expect(try source(renderer).contains("CoverageAppearance.luma"))
    }
  }
  @Test func retiredRenderingAndResourcesAreAbsent() throws {
    let fm = FileManager.default
    #expect(
      !fm.fileExists(
        atPath: sourceRoot.appendingPathComponent("Resources/coverage_credit.json").path))
    let removed = [
      "CoverageHair", "coverageHair", "prepareCoverageHairs", "creditCoverageCells",
      "ScanInset", "ScanOrbit", "OrbitUniforms", "compositeScanInset", "phoneFrustum",
      "coverage_credit.json", "insetEnabled",
    ]
    let files = try #require(fm.enumerator(at: sourceRoot, includingPropertiesForKeys: nil))
    for case let url as URL in files where ["swift", "metal"].contains(url.pathExtension) {
      let source = try String(contentsOf: url, encoding: .utf8)
      for name in removed {
        #expect(!source.contains(name), "\(url.lastPathComponent) still references \(name)")
      }
    }
    let app = sourceRoot.deletingLastPathComponent().deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("App")
    for name in ["CameraScreen.swift", "CameraActions.swift"] {
      let source = try String(contentsOf: app.appendingPathComponent(name), encoding: .utf8)
      for symbol in removed { #expect(!source.contains(symbol)) }
    }
  }
  private var sourceRoot: URL {
    URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
      .deletingLastPathComponent().appendingPathComponent("Sources/LiveSplat")
  }
}
