#if os(iOS)
  import Foundation
  @preconcurrency import SceneKit
  import UIKit
  import simd

  @MainActor final class TexturedSceneView: SCNView {
    var resized: (() -> Void)?
    private var size = CGSize.zero

    override func layoutSubviews() {
      super.layoutSubviews()
      guard size != bounds.size else { return }
      size = bounds.size
      resized?()
    }
  }

  @MainActor final class PlaceBlockScene {
    private typealias Ticket = BlockLoader.Ticket
    private weak var view: TexturedSceneView?
    private let scans: [SCNNode]
    private let coarse: [[SCNNode]]
    private let loader: BlockLoader
    private let session: BlockSession
    private var metadata: Task<Void, Never>?
    private var versions: [Int?]
    private var faces = TexturedWalls.Faces.doubleSided
    private var nodes = [Ticket: PlaceBlockNode]()
    private var shown = Set<Ticket>()
    private var preparing: (ticket: Ticket, task: Task<PlaceBlockNode?, Never>)?
    private var playback: BlockPlayback?
    private var opening: Task<Void, Never>?
    private var observers = [NSObjectProtocol]()

    init?(view: TexturedSceneView, detail: BlockDetail, session: BlockSession) {
      // Reuse the actual placement nodes from PlaceModelScene.load, in file order.
      guard let scene = view.scene else { return nil }
      let scans = scene.rootNode.childNodes.filter { $0.camera == nil }
      guard scans.count == detail.versions.count else { return nil }
      self.view = view
      self.scans = scans
      coarse = scans.map { $0.childNodes.filter { !$0.isHidden } }
      versions = []
      self.session = session
      let previous = session.closing
      session.closing = nil
      loader = BlockLoader(feed: detail.models.feed, store: .shared, ceiling: session.ceiling)
      opening = Task { [weak self] in
        await previous?.value
        guard !Task.isCancelled, let self else { return }
        self.session.afterRelease { [weak self] in
          guard let self, self.opening?.isCancelled == false else { return }
          self.start()
        }
      }
    }

    private func start() {
      playback = BlockPlayback(loader: loader, camera: { [weak self] in self?.inputs() },
        display: { [weak self] in self?.display($0) })
      observe(UIApplication.didReceiveMemoryWarningNotification) { [session] in
        session.warning()
        $0.warning()
      }
      observe(UIApplication.didEnterBackgroundNotification) { $0.setBackground(true) }
      observe(UIApplication.didBecomeActiveNotification) { $0.setBackground(false) }
      view?.resized = { [weak self] in self?.moved() }
      playback?.setBackground(UIApplication.shared.applicationState == .background)
      moved()
    }

    private func observe(_ name: Notification.Name, _ action: @escaping @MainActor (BlockPlayback) -> Void) {
      observers.append(NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) {
        [weak self] _ in
        MainActor.assumeIsolated { if let playback = self?.playback { action(playback) } }
      })
    }

    func configure(_ detail: BlockDetail, faces: TexturedWalls.Faces) {
      if self.faces != faces {
        self.faces = faces
        for node in nodes.values { node.apply(faces) }
      }
      if versions != detail.versions {
        versions = detail.versions
        metadata?.cancel()
        metadata = Task { await PlaceModelStore.shared.rememberBlocks(detail.models) }
        moved()
      }
    }

    func moved() { playback?.changed() }

    private func inputs() -> BlockPlayback.Inputs? {
      guard let view, let eye = view.pointOfView, let camera = eye.camera,
        view.bounds.width > 0, view.bounds.height > 0 else { return nil }
      func pose(_ node: SCNNode) -> BlockCamera.Pose {
        let m = node.simdWorldTransform.columns
        func xyz(_ v: SIMD4<Float>) -> SIMD3<Double> { SIMD3(Double(v.x), Double(v.y), Double(v.z)) }
        return .init(x: xyz(m.0), y: xyz(m.1), z: xyz(m.2), at: xyz(m.3))
      }
      let lens = BlockCamera(camera: pose(eye), width: Double(view.bounds.width), height: Double(view.bounds.height),
        scale: Double(view.contentScaleFactor), degrees: Double(camera.fieldOfView),
        horizontal: camera.projectionDirection == .horizontal)
      return scans.indices.map { i in
        guard let version = versions[i], let local = lens.view(in: pose(scans[i])) else { return nil }
        return BlockLoader.Input(version: version, view: local)
      }
    }

    private func display(_ frame: BlockLoader.Frame) {
      let change = BlockDisplay(draw: frame.draw, versions: versions, ready: Set(nodes.keys), previous: shown)
      SCNTransaction.begin()
      SCNTransaction.disableActions = true
      for ticket in change.detach { nodes[ticket]?.removeFromParentNode() }
      for ticket in change.attach {
        if let node = nodes[ticket] { scans[ticket.key.model].addChildNode(node) }
      }
      for i in scans.indices {
        for child in coarse[i] { child.isHidden = change.detailed.contains(i) }
      }
      shown = change.shown
      var retired = [BlockRetirement]()
      for ticket in frame.remove {
        if preparing?.ticket == ticket { preparing?.task.cancel() }
        if let node = nodes.removeValue(forKey: ticket) {
          let release = session.retire(loader, ticket)
          node.retirement = release
          retired.append(release)
        }
      }
      if !retired.isEmpty {
        SCNTransaction.completionBlock = { @Sendable [retired] in withExtendedLifetime(retired) {} }
      }
      SCNTransaction.commit()
      if let work = frame.prepare { prepare(work) }
    }

    private func prepare(_ work: BlockLoader.Work) {
      let ticket = work.ticket
      let task = Task.detached(priority: .userInitiated) { [weak view, faces] () -> PlaceBlockNode? in
        guard let node = await PlaceBlockNode.decode(work), let view else { return nil }
        let ready = await node.prepare(on: view, faces: faces)
        return ready || Task.isCancelled ? node : nil
      }
      preparing = (ticket, task)
      Task { [weak self, loader] in
        let node = await task.value
        guard let self, self.playback != nil else { return }
        self.preparing = nil
        if task.isCancelled {
          if let node { node.retirement = session.retire(loader, ticket) }
          else { await loader.removed(ticket) }
        } else if let node {
          node.apply(self.faces)
          self.nodes[ticket] = node
          await loader.standing(ticket)
        } else { await loader.failed(ticket) }
      }
    }

    func close() -> Task<Void, Never> {
      metadata?.cancel()
      opening?.cancel()
      playback?.close()
      playback = nil
      view?.resized = nil
      for observer in observers { NotificationCenter.default.removeObserver(observer) }
      preparing?.task.cancel()
      display(.init(prepare: nil, draw: [], levelZero: Array(scans.indices), remove: Array(nodes.keys)))
      return Task { [loader, opening, preparing, metadata] in
        _ = await loader.suspend()
        await metadata?.value
        await opening?.value
        _ = await preparing?.task.value
        await loader.close()
      }
    }
  }
#endif
