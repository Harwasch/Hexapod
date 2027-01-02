#if os(iOS)
  import Foundation
  @preconcurrency import GLTFKit2
  import LiveSplat
  @preconcurrency import Metal
  @preconcurrency import SceneKit
  import SwiftUI
  import Synchronization
  import UIKit
  import simd

  /// All finished scans of one place in one scene. The photos already hold the room's
  /// light, so the surfaces are drawn as photographed.
  struct PlaceModelScene: @unchecked Sendable {
    let scene: SCNScene

    static func load(_ files: [PlaceModelFile]) async throws -> Self {
      let scene = SCNScene()
      for file in files {
        let asset = try await NativeMesh.load(file.url)
        try Task.checkCancellation()
        guard let model = GLTFSCNSceneSource(asset: asset.value).defaultScene else {
          throw LiveSplatError.unavailable
        }
        let node = SCNNode()
        if let p = file.pose, p.count == 7, p.allSatisfy(\.isFinite) {
          node.simdPosition = SIMD3(Float(p[0]), Float(p[1]), Float(p[2]))
          node.simdOrientation = simd_normalize(simd_quatf(ix: Float(p[3]), iy: Float(p[4]), iz: Float(p[5]), r: Float(p[6])))
        }
        for child in model.rootNode.childNodes { node.addChildNode(child) }
        scene.rootNode.addChildNode(node)
      }
      let result = Self(scene: scene)
      for node in result.surfaces {
        for material in node.geometry?.materials ?? [] { material.lightingModel = .constant }
      }
      return result
    }

    var surfaces: [SCNNode] {
      var result = [SCNNode](), nodes = [scene.rootNode]
      while let node = nodes.popLast() {
        if node.geometry != nil { result.append(node) }
        nodes.append(contentsOf: node.childNodes)
      }
      return result
    }

    /// SceneKit splits its work over the threads Swift's tasks share and waits for it. From inside
    /// such a task three pictures at once took every thread and waited forever (build 94).
    private static let studio = DispatchQueue(label: "place-pictures", qos: .userInitiated)

    /// The picture for Places: a room seen into from a corner above, near walls left out.
    static func picture(_ files: [PlaceModelFile]) async -> Data? {
      guard let model = try? await load(files), !Task.isCancelled else { return nil }
      // The same triangles as plain numbers: they decide where to look from.
      var corners = [SIMD3<Float>]()
      for file in files {
        guard let bytes = ScanPreviewGeometry.mapped(file.url, limit: PlaceModelGeometry.limit),
          let part = PlaceModelGeometry.corners(bytes, pose: file.pose) else {
          corners = []
          break
        }
        corners += part
      }
      let seen = corners
      // Scrolled on while it waited in line: nobody needs it any more.
      let gone = Mutex(false)
      return await withTaskCancellationHandler {
        await withCheckedContinuation { done in
          studio.async {
            let skip = gone.withLock { $0 }
            done.resume(returning: skip ? nil : autoreleasepool { model.draw(seen) })
          }
        }
      } onCancel: {
        gone.withLock { $0 = true }
      }
    }

    private func draw(_ triangles: [SIMD3<Float>]) -> Data? {
      let surfaces = surfaces
      let walls = TexturedWalls(kind: .cloudGLB, determinants: surfaces.map { $0.simdWorldTransform.determinant })
      let cut = walls.faces(cutaway: true) == .cullBack
      var corners = [SIMD3<Float>]()
      for node in surfaces {
        for material in node.geometry?.materials ?? [] {
          material.cullMode = .back
          material.isDoubleSided = !cut
        }
        let box = node.boundingBox, world = node.simdWorldTransform
        for x in [box.min.x, box.max.x] {
          for y in [box.min.y, box.max.y] {
            for z in [box.min.z, box.max.z] {
              let p = world * SIMD4(x, y, z, 1)
              corners.append(SIMD3(p.x, p.y, p.z))
            }
          }
        }
      }
      guard !corners.isEmpty, let device = MTLCreateSystemDefaultDevice() else { return nil }
      let view = triangles.isEmpty ? nil : GalleryCamera.view(triangles, cut: cut)
      let p = (view?.orbit ?? GalleryCamera.fit(corners)).pose
      let eye = SCNNode()
      let camera = SCNCamera()
      camera.fieldOfView = CGFloat(2 * atan(1 / GalleryCamera.focal) * 180 / .pi)
      if let view {
        camera.zNear = Double(view.near)
        camera.zFar = Double(view.near) + Double(view.orbit.distance) * 4
      } else { camera.automaticallyAdjustsZRange = true }
      eye.camera = camera
      eye.simdTransform = simd_float4x4(columns: (
        SIMD4(p[0], p[4], p[8], 0), SIMD4(p[1], p[5], p[9], 0),
        SIMD4(p[2], p[6], p[10], 0), SIMD4(p[3], p[7], p[11], 1)))
      scene.rootNode.addChildNode(eye)
      scene.background.contents = UIColor(HexStyle.bg)
      let renderer = SCNRenderer(device: device, options: nil)
      renderer.scene = scene
      renderer.pointOfView = eye
      guard renderer.prepare(scene, shouldAbortBlock: nil) else { return nil }
      return renderer.snapshot(atTime: 0, with: CGSize(width: 640, height: 640),
        antialiasingMode: .multisampling4X).pngData()
    }
  }

  /// A place whose scans were made elsewhere, or whose recordings left this phone.
  @MainActor struct PlaceModelCanvas: View {
    let models: PlaceModels
    let controls: PlaceViewer
    @State private var mesh: TexturedModel?

    private struct Load: Equatable {
      let parts: [PlaceModelPart]
      let retry: Int
    }

    var body: some View {
      Group {
        if let mesh {
          TexturedView(scene: mesh.scene, controls: controls,
            faces: mesh.walls.faces(cutaway: controls.cutaway)).id(controls.focus)
        } else if controls.failed {
          Image(systemName: "cube").accessibilityLabel("Model unavailable")
        } else { ProgressView() }
      }.task(id: Load(parts: models.parts, retry: controls.retry)) {
        controls.loading = true
        controls.failed = false
        defer { if !Task.isCancelled { controls.loading = false } }
        do {
          let files = try await PlaceModelStore.shared.files(models.feed, models.parts)
          mesh = TexturedModel(try await PlaceModelScene.load(files).scene, kind: .cloudGLB)
          controls.canCut = mesh?.walls.canCut == true
          controls.rendered = true
        } catch { if !Task.isCancelled { controls.failed = mesh == nil } }
      }
    }
  }
#endif
