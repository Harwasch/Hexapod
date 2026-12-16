#if canImport(RealityKit) && os(iOS)
  @preconcurrency import ARKit
  @preconcurrency import Metal
  @preconcurrency import RealityKit
  import Foundation
  import Darwin
  import os
  import UIKit
  import simd

  /// Read-only published slots and locked camera snapshots. Like MetalPreview,
  /// RealityKit owns AR compositing and its command buffer: no second AR session,
  /// camera readback, or new world origin. Saved PLY uses keepCrs world metres.
  public final class SavedSplatRenderer: @unchecked Sendable {
    private struct Uniforms {
      var view: simd_float4x4
      var projection: simd_float4x4
      var viewport: SIMD4<Float>
    }
    private let standard, hdr: any MTLRenderPipelineState
    private let lock = NSLock()
    private var liveCamera = false
    private var liveMatrices: (simd_float4x4, simd_float4x4)?
    private var uniforms = Uniforms(view: matrix_identity_float4x4,
      projection: matrix_identity_float4x4, viewport: SIMD4(1, 1, 0, 0))

    private final class Slot {
      let points: SplatStorage
      let order: any MTLBuffer
      var selection: SplatSelection
      init(points: SplatStorage, order: any MTLBuffer, count: Int) {
        self.points = points
        self.order = order
        selection = SplatSelection(count: count)
      }
    }
    private let slots: [Slot]
    private var flights = SplatFlights()
    private var budget: SplatBudget
    private let tree: SplatTree?
    private let radix: SplatRadix
    private let sortQueue: any MTLCommandQueue
    private let staging = DispatchQueue(label: "scan.splat.staging", qos: .userInitiated)

    public convenience init(scene: SavedSplat) throws {
      try self.init(tree: nil, training: scene.gaussians)
    }
    public convenience init(tree: SplatTree) throws {
      try self.init(tree: tree, training: [])
    }

    // Unhosted Metal tests supply a fixture budget. The public app initializers
    // always respect process headroom, including a zero reading under pressure.
    init(tree: SplatTree?, training: [SavedGaussian],
      availableMemory: Int = Int(os_proc_available_memory())) throws {
      guard let device = MTLCreateSystemDefaultDevice(), let queue = device.makeCommandQueue()
      else { throw LiveSplatError.unavailable }
      let limit = SplatBudget.capacity(available: availableMemory, maxBuffer: device.maxBufferLength)
      let capacity = min(limit, tree?.total ?? training.count)
      // One expansion of the root must always fit. Training has no LOD.
      guard capacity >= min(131072, tree?.total ?? training.count), capacity >= training.count
      else { throw LiveSplatError.unavailable }
      self.tree = tree
      sortQueue = queue
      budget = SplatBudget(capacity: capacity)
      radix = try SplatRadix(device: device, capacity: capacity)
      func shared(_ bytes: Int) throws -> any MTLBuffer {
        guard let b = device.makeBuffer(length: bytes, options: .storageModeShared)
        else { throw LiveSplatError.unavailable }
        return b
      }
      let first = try SplatStorage(device: device, capacity: capacity)
      for (i, point) in training.enumerated() {
        first.write(try PackedSplat(point), at: i)
      }
      let second = tree == nil ? first : try SplatStorage(device: device, capacity: capacity)
      slots = try [first, second].map {
        Slot(points: $0, order: try shared(capacity * 4), count: training.count)
      }
      let library = try device.makeDefaultLibrary(bundle: .module)
      func pipeline(_ format: MTLPixelFormat) throws -> any MTLRenderPipelineState {
        let descriptor = MTLRenderPipelineDescriptor()
        guard let vertex = library.makeFunction(name: "savedSplatVertex"),
          let fragment = library.makeFunction(name: "savedSplatFragment"),
          let attachment = descriptor.colorAttachments[0]
        else { throw LiveSplatError.unavailable }
        descriptor.vertexFunction = vertex
        descriptor.fragmentFunction = fragment
        attachment.pixelFormat = format
        attachment.isBlendingEnabled = true
        attachment.sourceRGBBlendFactor = .one
        attachment.destinationRGBBlendFactor = .oneMinusSourceAlpha
        attachment.sourceAlphaBlendFactor = .one
        attachment.destinationAlphaBlendFactor = .oneMinusSourceAlpha
        return try device.makeRenderPipelineState(descriptor: descriptor)
      }
      standard = try pipeline(.bgra8Unorm)
      hdr = try pipeline(.rgba16Float)
    }

    /// Update projection even during a sort. Return false only when an earlier
    /// draw is draining and the on-demand viewer needs to retry next frame.
    /// Completion is called only for a submitted update (nil on failure).
    @discardableResult public func update(view: simd_float4x4, projection: simd_float4x4,
      size: SIMD2<Float>, opacity: Float,
      completion: @escaping @Sendable (Double?) -> Void = { _ in }) -> Bool {
      let pose = view.inverse
      let camera = SplatView(eye: pose.columns.3.xyz3, right: pose.columns.0.xyz3,
        up: pose.columns.1.xyz3, back: pose.columns.2.xyz3,
        focal: SIMD2(projection.columns.0.x, projection.columns.1.y),
        size: size, far: projection.columns.3.z / (1 + projection.columns.2.z))
      return lock.withLock {
        uniforms = Uniforms(view: view, projection: projection,
          viewport: SIMD4(max(1,size.x), max(1,size.y), opacity, 0))
        guard let slot = flights.begin(camera) else { return !flights.blocked }
        let target = budget.target
        staging.async { [self] in
          stage(slot, camera: camera, target: target, completion: completion)
        }
        return true
      }
    }

    public var ready: Bool { lock.withLock { flights.ready } }
    var drawCount: Int { lock.withLock { flights.current.map { slots[$0].selection.count } ?? 0 } }

    private func stage(_ index: Int, camera: SplatView, target: Int,
      completion: @escaping @Sendable (Double?) -> Void) {
      let slot = slots[index]
      if let tree {
        let selected = tree.select(camera, budget: target)
        if selected.ids != slot.selection.ids {
          tree.bytes.withUnsafeBytes { bytes in
            var offset = 0
            for id in selected.ids {
              let node = tree.nodes[id]
              slot.points.upload(bytes.baseAddress!.advanced(by: node.start * 32),
                at: offset, count: node.count)
              offset += node.count
            }
          }
          slot.selection = selected
        }
      }
      let count = slot.selection.count
      let finish: @Sendable (Double?) -> Void = { [self] seconds in
        lock.withLock { flights.finish(camera, success: seconds != nil) }
        completion(seconds)
      }
      guard count > 0 else { finish(0); return }
      guard let command = sortQueue.makeCommandBuffer() else { finish(nil); return }
      do {
        try radix.encode(command, points: slot.points, order: slot.order, count: count, back: camera.back)
        command.addCompletedHandler { buffer in
          finish(buffer.status == .completed ? buffer.gpuEndTime - buffer.gpuStartTime : nil)
        }
        command.commit()
      } catch {
        finish(nil)
      }
    }

    /// The ARView fills the screen; its bounds include the overlay's safe areas.
    public func setViewport(_ size: CGSize) {
      lock.withLock {
        let width = Float(max(1, size.width))
        let height = Float(max(1, size.height))
        if uniforms.viewport.x != width || uniforms.viewport.y != height {
          uniforms.viewport.x = width
          uniforms.viewport.y = height
          liveMatrices = nil
        }
      }
    }
    public func setLiveCamera(_ enabled: Bool) {
      lock.withLock { liveCamera = enabled; liveMatrices = nil }
    }
    /// The app is portrait-only. Retain only value matrices, never the ARFrame.
    /// Sorting can lag one request while projection follows every live frame.
    public func offer(_ frame: ARFrame) {
      let size = lock.withLock { uniforms.viewport }
      let viewport = CGSize(width: CGFloat(size.x), height: CGFloat(size.y))
      let view = frame.camera.viewMatrix(for: .portrait)
      let projection = frame.camera.projectionMatrix(for: .portrait, viewportSize: viewport,
        zNear: 0.02, zFar: 100)
      lock.withLock { if liveCamera { liveMatrices = (view, projection) } }
    }

    public func render(to target: any MTLTexture, command: any MTLCommandBuffer, clear: Bool, cuts: [RoomSlab] = []) {
      var snapshot = lock.withLock { () -> (Uniforms, Int?) in
        var values = uniforms
        if let liveMatrices { values.view = liveMatrices.0; values.projection = liveMatrices.1 }
        return (values, flights.acquire())
      }
      if let slot = snapshot.1 {
        let drawn = slots[slot].selection.count
        command.addCompletedHandler { [self] buffer in
          lock.withLock {
            flights.release(slot)
            if tree != nil && buffer.status == .completed {
              budget.record(seconds: buffer.gpuEndTime - buffer.gpuStartTime, drawn: drawn)
            }
          }
        }
      }
      let pass = MTLRenderPassDescriptor()
      pass.colorAttachments[0].texture = target
      pass.colorAttachments[0].loadAction = clear ? .clear : .load
      pass.colorAttachments[0].storeAction = .store
      pass.colorAttachments[0].clearColor = MTLClearColor(red: 0.018, green: 0.03, blue: 0.035, alpha: 1)
      guard let encoder = command.makeRenderCommandEncoder(descriptor: pass) else { return }
      guard let slot = snapshot.1 else { encoder.endEncoding(); return }
      let active = slots[slot]
      let count = active.selection.count
      guard count > 0 else { encoder.endEncoding(); return }
      encoder.setRenderPipelineState(target.pixelFormat == .rgba16Float ? hdr : standard)
      var split = UInt32(active.points.split)
      encoder.setVertexBuffer(active.points.first, offset: 0, index: 0)
      encoder.setVertexBuffer(active.points.second, offset: 0, index: 4)
      encoder.setVertexBytes(&split, length: 4, index: 5)
      encoder.setVertexBuffer(active.order, offset: 0, index: 1)
      snapshot.0.viewport.w = Float(cuts.count)
      bindRoomCuts(cuts, encoder: encoder, vertex: true)
      encoder.setVertexBytes(&snapshot.0, length: MemoryLayout<Uniforms>.stride, index: 2)
      encoder.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4, instanceCount: count)
      encoder.endEncoding()
    }
    public func composite(_ context: ARView.PostProcessContext) {
      let blit = context.commandBuffer.makeBlitCommandEncoder()
      blit?.copy(from: context.sourceColorTexture, to: context.targetColorTexture)
      blit?.endEncoding()
      render(to: context.targetColorTexture, command: context.commandBuffer, clear: false)
    }
  }
#endif
