@preconcurrency import ARKit
import Capture
import Foundation
import LiveSplat
import RealityKit
import SwiftUI
import UIKit

/// Resolve the ARView already in this window, once. Only the surface with
/// this camera's delegate is eligible. No new session or delegate, and
/// neither the window nor the camera is kept alive by the inset.
@MainActor private final class CameraWindow {
  weak var marker: UIView?
  weak var session: ARSession?

  private func find(_ view: UIView, feed: CameraFrameFeed) -> ARSession? {
    if let ar = view as? ARView, ar.session.delegate === feed { return ar.session }
    for child in view.subviews {
      if let found = find(child, feed: feed) { return found }
    }
    return nil
  }

  private func resolve(_ feed: CameraFrameFeed) {
    if session?.delegate !== feed, let window = marker?.window {
      session = find(window, feed: feed)
    }
  }

  func hasFrame(_ feed: CameraFrameFeed) -> Bool {
    resolve(feed)
    return session?.delegate === feed && session?.currentFrame != nil
  }

  func sample(_ feed: CameraFrameFeed) -> (points: [SIMD3<Float>], lost: Bool, exposure: CaptureExposure?) {
    resolve(feed)
    guard let frame = session?.currentFrame else { return ([], false, nil) }
    let exposure = feed.camera.exposure(frame)
    guard case .normal = frame.camera.trackingState else { return ([], true, exposure) }
    return (frame.rawFeaturePoints?.points ?? [], false, exposure)
  }
}

@MainActor private struct WindowMarker: UIViewRepresentable {
  let owner: CameraWindow
  func makeUIView(context: Context) -> UIView {
    let view = UIView()
    owner.marker = view
    return view
  }
  func updateUIView(_ view: UIView, context: Context) {}
}

/// Camera readiness is set at attachment. Only the first AR frame removes
/// the visual cover. No camera delegate or recording condition changes.
@MainActor struct CameraOpening: View {
  let feed: CameraFrameFeed
  @State private var camera = CameraWindow()
  @State private var ready = false
  @Environment(\.scenePhase) private var phase

  var body: some View {
    if !ready {
      ZStack {
        HexStyle.bg
        Image("EmptyRoom").resizable().scaledToFit().frame(maxWidth: 210)
        WindowMarker(owner: camera).frame(width: 1, height: 1)
      }.ignoresSafeArea().allowsHitTesting(false).accessibilityHidden(true)
        .task(id: phase) {
          guard phase == .active else { return }
          while !Task.isCancelled {
            if camera.hasFrame(feed) { ready = true; return }
            do { try await Task.sleep(for: .milliseconds(60)) } catch { return }
          }
        }
    }
  }
}

@MainActor struct FeaturePointPreview: View {
  let model: CameraModel
  @Binding var warnings: [String]
  @State private var camera = CameraWindow()
  @State private var points = [SIMD3<Float>]()
  @Environment(\.scenePhase) private var phase

  var body: some View {
    let dots = points
    Canvas { context, size in
      for point in dots {
        let rect = CGRect(x: CGFloat(point.x) * (size.width - 2), y: CGFloat(point.y) * (size.height - 2),
          width: 2, height: 2)
        context.fill(Path(ellipseIn: rect), with: .color(HexStyle.ink.opacity(Double(point.z))))
      }
    }
    .padding(8).frame(width: 88, height: 88)
    .background(HexStyle.bg.opacity(0.75), in: RoundedRectangle(cornerRadius: HexStyle.large))
    .opacity(dots.isEmpty ? 0 : 1)
    .background { WindowMarker(owner: camera) }
    .allowsHitTesting(false)
    .accessibilityElement(children: .ignore).accessibilityLabel("Scan preview")
    .accessibilityIdentifier("scan.inset")
    .task(id: phase == .active && !model.capturePhase.isPaused) {
      guard phase == .active && !model.capturePhase.isPaused else { return }
      var footprint = ScanFootprint()
      if LaunchMode.current.isUITest {
        #if DEBUG
          if LaunchMode.current.usesFixtureProviders,
            ProcessInfo.processInfo.arguments.contains("-uiTestScanWarnings") {
            warnings = ScanReadout.warnings(motion: "Slow down", trackingLost: true, hot: true,
              exposure: CaptureExposure(durationS: 1.0 / 30, iso: 1600), fps: 30, remaining: 100 << 20)
          }
        #endif
        return
      }
      var remaining: Int64?
      var count = 0
      while !Task.isCancelled {
        let sample = camera.sample(model.frameFeed)
        let hot = PhoneModel.tooHot
        if !hot && !sample.points.isEmpty {
          footprint.observe(sample.points)
          points = footprint.projected()
        }
        if count % 10 == 0 {
          let folder = CaptureRow.root
          remaining = await Task.detached(priority: .utility) {
            try? folder.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
              .volumeAvailableCapacityForImportantUsage
          }.value
        }
        guard !Task.isCancelled else { return }
        warnings = ScanReadout.warnings(motion: nil, trackingLost: sample.lost, hot: hot,
          exposure: sample.exposure, fps: model.frameFeed.camera.settings.0?.framesPerSecond, remaining: remaining)
        count += 1
        do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
      }
    }
    .onChange(of: model.previewGeneration, initial: true) { _, generation in
      guard LaunchMode.current.isUITest, generation > 0, let renderer = model.liveSplat else { return }
      var footprint = ScanFootprint()
      footprint.observe(renderer.splats.map {
        SIMD3(Float($0.position.x), Float($0.position.y), Float($0.position.z))
      })
      #if DEBUG
        if renderer.splats.isEmpty, LaunchMode.current.usesFixtureProviders {
          footprint.observe(FixtureCaptureRecording.simulatedRoom().vertices)
        }
      #endif
      points = footprint.projected()
    }
    .onDisappear { warnings = [] }
  }
}
