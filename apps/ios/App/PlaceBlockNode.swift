#if os(iOS)
  import Foundation
  @preconcurrency import GLTFKit2
  @preconcurrency import Metal
  @preconcurrency import SceneKit
  import simd

  /// Built and prepared in isolation. Only the main actor uses it after handoff.
  final class PlaceBlockNode: SCNNode, @unchecked Sendable {
    private var surfaces = [SCNMaterial]()
    var retirement: BlockRetirement?

    func apply(_ faces: TexturedWalls.Faces) {
      for material in surfaces { TexturedWalls.apply(faces, to: material) }
    }

    static func prepare(_ work: BlockLoader.Work, faces: TexturedWalls.Faces) async -> PlaceBlockNode? {
      guard !Task.isCancelled, work.block.accepts(work.data),
        let asset = try? await NativeMesh.load(work.data), !Task.isCancelled else { return nil }
      defer { withExtendedLifetime(asset) {} }
      return autoreleasepool {
        SCNTransaction.begin()
        SCNTransaction.disableActions = true
        defer { SCNTransaction.commit() }
        guard let scene = GLTFSCNSceneSource(asset: asset.value).defaultScene,
          let device = MTLCreateSystemDefaultDevice() else { return nil }
        let node = PlaceBlockNode()
        for child in scene.rootNode.childNodes { node.addChildNode(child) }
        guard node.check(work.block), !Task.isCancelled else { return nil }
        let renderer = SCNRenderer(device: device, options: nil)
        // Warm both cutaway states before making the node available to the view.
        for mode in [faces == .cullBack ? TexturedWalls.Faces.doubleSided : .cullBack, faces] {
          node.apply(mode)
          guard renderer.prepare(node, shouldAbortBlock: { Task.isCancelled }) else { return nil }
        }
        return node
      }
    }

    private func check(_ block: Block) -> Bool {
      var surface = BlockSurface(), nodes = childNodes
      while let node = nodes.popLast() {
        nodes += node.childNodes
        guard let geometry = node.geometry else { continue }
        guard let p = geometry.sources(for: .vertex).first, let uv = geometry.sources(for: .texcoord).first,
          geometry.elements.count == 1, let element = geometry.elements.first, element.primitiveType == .triangles,
          geometry.materials.count == 1, let material = geometry.materials.first,
          let texture = material.diffuse.contents as? any MTLTexture, let picture = block.pictures.first,
          picture.accepts(width: texture.width, height: texture.height, format: texture.pixelFormat.rawValue,
            allocated: texture.allocatedSize) else { return false }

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
        let owned = SCNGeometry(sources: [p, uv], elements: [triangles])
        material.lightingModel = .constant
        surfaces.append(material)
        owned.materials = [material]
        node.geometry = owned
      }
      return surfaces.count == 1 && surface.agrees(with: block)
    }
  }
#endif
