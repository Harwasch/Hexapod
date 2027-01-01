#if os(iOS)
  import Foundation
  @preconcurrency import GLTFKit2
  @preconcurrency import Metal
  @preconcurrency import SceneKit
  import simd

  /// Built in isolation. Only the main actor edits it once preparation begins.
  final class PlaceBlockNode: SCNNode, @unchecked Sendable {
    private var surfaces = [SCNMaterial]()
    var retirement: BlockRetirement?

    func apply(_ faces: TexturedWalls.Faces) {
      for material in surfaces { TexturedWalls.apply(faces, to: material) }
    }

    static func decode(_ work: BlockLoader.Work) async -> PlaceBlockNode? {
      guard !Task.isCancelled, work.block.accepts(work.data),
        let asset = try? await NativeMesh.load(work.data), !Task.isCancelled else { return nil }
      defer { withExtendedLifetime(asset) {} }
      return autoreleasepool {
        SCNTransaction.begin()
        SCNTransaction.disableActions = true
        defer { SCNTransaction.commit() }
        guard let scene = GLTFSCNSceneSource(asset: asset.value).defaultScene else { return nil }
        let node = PlaceBlockNode()
        for child in scene.rootNode.childNodes { node.addChildNode(child) }
        guard node.check(work.block), !Task.isCancelled else { return nil }
        return node
      }
    }

    @MainActor func prepare(on view: SCNView, faces: TexturedWalls.Faces) async -> Bool {
      await faces.prepareBoth { mode in
        apply(mode)
        // Cancellation cannot take the node back from SceneKit before this callback.
        return await withCheckedContinuation { done in
          // SceneKit may call back on its own thread: never inherit the main actor here.
          view.prepare([self], completionHandler: { @Sendable ready in done.resume(returning: ready) })
        }
      }
    }

    private func check(_ block: Block) -> Bool {
      var surface = BlockSurface(), nodes = childNodes
      var atlas: ObjectIdentifier?
      while let node = nodes.popLast() {
        nodes += node.childNodes
        guard let geometry = node.geometry else { continue }
        guard let p = geometry.sources(for: .vertex).first, let uv = geometry.sources(for: .texcoord).first,
          geometry.elements.count == 1, let element = geometry.elements.first, element.primitiveType == .triangles,
          geometry.materials.count == 1, let material = geometry.materials.first,
          let texture = material.diffuse.contents as? any MTLTexture, let picture = block.pictures.first,
          picture.accepts(width: texture.width, height: texture.height, format: texture.pixelFormat.rawValue,
            allocated: texture.allocatedSize) else { return false }

        if let atlas, atlas != ObjectIdentifier(texture) { return false }
        atlas = ObjectIdentifier(texture)

        // GLTFKit2 uses bytesNoCopy for indices into the asset's fallback buffer.
        // Own the indices after the asset is gone, including for CPU hit testing.
        let indices = element.data.withUnsafeBytes { Data($0) }
        let m = node.simdWorldTransform.columns
        var transform = PlaceModelGeometry.Transform()
        func xyz(_ v: SIMD4<Float>) -> SIMD3<Float> { SIMD3(v.x, v.y, v.z) }
        (transform.x, transform.y, transform.z, transform.at) = (xyz(m.0), xyz(m.1), xyz(m.2), xyz(m.3))
        guard surface.add(points: p.data, uv: uv.data, indices: indices, stride: element.bytesPerIndex,
          transform: transform) else { return false }
        let triangles = SCNGeometryElement(data: indices, primitiveType: .triangles,
          primitiveCount: element.primitiveCount, bytesPerIndex: element.bytesPerIndex)
        // What no photo saw has its color on the points, which SceneKit multiplies the picture by.
        let owned = SCNGeometry(sources: [p, uv] + geometry.sources(for: .color).prefix(1), elements: [triangles])
        material.lightingModel = .constant
        surfaces.append(material)
        owned.materials = [material]
        node.geometry = owned
      }
      return surface.agrees(with: block)
    }
  }
#endif
