import LiveLink
import SwiftUI

@MainActor struct BuildingScreen: View {
  let row: CaptureRow
  let fraction: Double
  let remaining: String
  let close: () -> Void
  let open: () -> Void
  var failed = false
  var paused = false
  var thermal = false
  var pause: (() -> Void)? = nil
  @State private var poster: UIImage?
  private var percent: Int { Int(100 * min(1, max(0, fraction))) }

  var body: some View {
    GeometryReader { geometry in
      ZStack {
        HexStyle.background
        if let poster {
          Image(uiImage: poster).resizable().scaledToFill()
            .frame(width: geometry.size.width, height: geometry.size.height).clipped()
        }
        HexStyle.shade.opacity(0.72)
        VStack(spacing: 22) {
          if let pause {
            Button(action: pause) { ring }
              .accessibilityLabel(paused ? "Resume" : "Pause")
              .accessibilityIdentifier(paused ? TrainingID.resume : TrainingID.pause)
          } else { ring }
          Text("\(percent)%").font(.counter(34)).accessibilityIdentifier(TrainingID.progress)
            .accessibilityValue(poster == nil ? "" : "\(percent)%")
          Text(remaining).font(.counter(15)).foregroundStyle(HexStyle.muted)
        }.position(x: geometry.size.width / 2, y: geometry.size.height / 2 - 18)
        VStack {
          HStack {
            Button(action: close) { RoundIcon(symbol: "xmark", size: 16) }
              .accessibilityLabel(pause == nil ? "Close" : "Cancel training")
              .accessibilityIdentifier("building.close")
            Spacer()
            if row.manifest?.simulated == true { SimulatedTag() }
            if thermal {
              Image(systemName: "thermometer.medium").accessibilityLabel("Warm")
                .accessibilityIdentifier(TrainingID.thermal)
            }
          }
          Spacer()
          Button(action: open) {
            HStack(spacing: 10) {
              Image(systemName: "mappin").foregroundStyle(HexStyle.teal)
              Text(row.placeName)
            }.panelAction()
          }.accessibilityIdentifier("building.place")
        }.padding(.top, 58).padding(.bottom, 44).padding(.horizontal, 20)
      }
    }.ignoresSafeArea().statusBarHidden().buttonStyle(.plain).foregroundStyle(.white)
      .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
      .task(id: row.id) { poster = await CapturePreview.image(directory: row.local.directory) }
  }

  private var ring: some View {
    ZStack {
      ScanArc(fraction: fraction, diameter: 220, stroke: 8)
      HexStyle.panel.frame(width: 200, height: 200)
        .overlay {
          if let poster { Image(uiImage: poster).resizable().scaledToFill() }
        }
        .overlay {
          Canvas { context, size in
            for x in stride(from: 4, to: Int(size.width), by: 14) {
              for y in stride(from: 4, to: Int(size.height), by: 14) {
                let rect = CGRect(x: CGFloat(x), y: CGFloat(y), width: 4, height: 4)
                context.fill(Path(ellipseIn: rect), with: .color(.white.opacity(0.35)))
              }
            }
          }
        }.clipShape(Circle())
      if paused || failed {
        RoundIcon(symbol: failed ? "exclamationmark" : "play.fill")
          .accessibilityLabel(failed ? "Build failed" : "Resume")
      }
    }.frame(width: 236, height: 236)
  }
}

/// Refresh the catalog independently of transfer progress. Only a published result reaches 100%.
@MainActor struct CloudBuildScreen: View {
  @State var row: CaptureRow
  let quality: ScanQuality
  let close: () -> Void
  let open: () -> Void
  @Environment(\.scenePhase) private var phase
  private var state: BuildState { BuildState(capture: row, job: nil) }
  private var fraction: Double {

    if state == .ready { return 1 }
    return min(0.99, state.progress ?? 0)
  }

  var body: some View {
    BuildingScreen(row: row, fraction: fraction,
      remaining: state == .failed ? "—" : quality.remaining(fraction: fraction),
      close: close, open: open, failed: state == .failed)
      .task(id: phase) {
        guard phase == .active else { return }
        if LaunchMode.current.showBuild {
          var updated = row
          await updated.refresh(configuration: ServiceConfiguration(defaults: .standard))
          row = updated
          return
        }
        guard !LaunchMode.current.isUITest, !row.local.isSimulated else { return }
        let config = ServiceConfiguration(defaults: .standard)
        while !Task.isCancelled {
          var updated = row
          await updated.refresh(configuration: config)
          guard !Task.isCancelled else { return }
          row = updated
          if state == .ready || state == .failed { return }
          do { try await Task.sleep(for: .seconds(3)) } catch { return }
        }
      }
  }
}
