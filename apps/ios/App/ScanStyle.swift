import LiveLink
import SwiftUI

extension View {
  func cameraGlass() -> some View {
    background(HexStyle.glass, in: Capsule())
      .background(.ultraThinMaterial, in: Capsule())
      .overlay(Capsule().strokeBorder(HexStyle.ink.opacity(0.08)))
  }
  func scanSheet(_ opacity: Double) -> some View {
    padding(20).background(HexStyle.up.opacity(opacity), in: RoundedRectangle(cornerRadius: HexStyle.large))
      .frame(maxWidth: 460).padding(.horizontal, 12).padding(.bottom, 28)
      .foregroundStyle(HexStyle.ink).buttonStyle(.plain)
  }
  func panelAction() -> some View {
    font(.instrument(.label, strong: true)).lineLimit(1).minimumScaleFactor(0.75)
      .frame(maxWidth: .infinity, minHeight: 56)
      .background(HexStyle.line, in: RoundedRectangle(cornerRadius: HexStyle.large))
  }
}

// The board paths use a 24-point view box. Stroke after scaling to preserve their weight.
enum ScanSymbol: Shape {
  case pin, settings, improving

  func path(in rect: CGRect) -> Path {
    var path = Path()
    switch self {
    case .pin:
      path.move(to: CGPoint(x: 12, y: 21))
      path.addCurve(to: CGPoint(x: 5, y: 10), control1: CGPoint(x: 12, y: 21), control2: CGPoint(x: 5, y: 14.8))
      path.addArc(center: CGPoint(x: 12, y: 10), radius: 7, startAngle: .degrees(180),
        endAngle: .degrees(360), clockwise: false)
      path.addCurve(to: CGPoint(x: 12, y: 21), control1: CGPoint(x: 19, y: 14.8), control2: CGPoint(x: 12, y: 21))
      path.closeSubpath()
      path.addEllipse(in: CGRect(x: 9.5, y: 7.5, width: 5, height: 5))
    case .settings:
      let knobs: [(CGFloat, CGFloat)] = [(16, 7), (10, 17)]
      for (x, y) in knobs {
        path.move(to: CGPoint(x: 4, y: y))
        path.addLine(to: CGPoint(x: x - 2, y: y))
        path.addEllipse(in: CGRect(x: x - 2, y: y - 2, width: 4, height: 4))
        path.move(to: CGPoint(x: x + 2, y: y))
        path.addLine(to: CGPoint(x: 20, y: y))
      }
    case .improving:
      path.addLines([CGPoint(x: 3, y: 17), CGPoint(x: 9, y: 11), CGPoint(x: 13, y: 15), CGPoint(x: 21, y: 7)])
      path.move(to: CGPoint(x: 15, y: 7))
      path.addLine(to: CGPoint(x: 21, y: 7))
      path.addLine(to: CGPoint(x: 21, y: 13))
    }
    return path.applying(CGAffineTransform(scaleX: rect.width / 24, y: rect.height / 24))
  }

  func icon(_ size: CGFloat) -> some View {
    let weight: CGFloat = self == .pin ? 2.2 : self == .settings ? 1.8 : 2
    return stroke(style: StrokeStyle(lineWidth: weight * size / 24, lineCap: .round, lineJoin: .round))
      .frame(width: size, height: size)
  }
}

/// A short worded button, used where an icon alone was unclear.
struct TextPill: View {
  let title: String
  var solid = true
  var body: some View {
    Text(title).font(.instrument(.body)).lineLimit(1).minimumScaleFactor(0.8)
      .foregroundStyle(HexStyle.ink).padding(.horizontal, 16).frame(minHeight: 44)
      .background {
        if solid { Capsule().fill(HexStyle.up) }
        else { Color.clear.cameraGlass() }
      }.contentShape(Capsule())
  }
}

struct RoundIcon: View {
  let symbol: String
  var solid = false
  var size: CGFloat = 18
  var body: some View {
    Image(systemName: symbol).font(.system(size: size, weight: .medium))
      .foregroundStyle(HexStyle.ink).frame(width: 44, height: 44)
      .background {
        if solid { Circle().fill(HexStyle.up) }
        else { Color.clear.cameraGlass() }
      }.contentShape(Circle())
  }
}

struct SimulatedTag: View {
  var body: some View {
    Text("Simulated").font(.instrument(.caption, strong: true)).foregroundStyle(HexStyle.ink)
      .padding(.horizontal, 9).padding(.vertical, 5).cameraGlass()
  }
}

struct LiveBadge: View {
  @Environment(\.accessibilityReduceMotion) private var reduced
  var body: some View {
    HStack(spacing: 6) {
      let dot = Circle().fill(HexStyle.live).frame(width: 8, height: 8)
      if reduced || LaunchMode.current.isUITest { dot }
      else {
        dot.phaseAnimator([false, true]) { mark, dim in
          mark.opacity(dim ? 0.35 : 1)
        } animation: { _ in .easeInOut(duration: 0.8) }
      }
      Text("Live").font(.instrument(.caption, strong: true))
    }.padding(.horizontal, 12).frame(minHeight: 32)
      .foregroundStyle(HexStyle.ink).cameraGlass()
  }
}

struct ScanArc: View {
  let fraction: Double
  var diameter: CGFloat = 16
  var stroke: CGFloat = 3
  var color = HexStyle.ink
  var body: some View {
    ZStack {
      Circle().stroke(HexStyle.ink.opacity(0.15), lineWidth: stroke)
      Circle().trim(from: 0, to: CGFloat(min(1, max(0, fraction))))
        .stroke(color, style: StrokeStyle(lineWidth: stroke, lineCap: .round))
        .rotationEffect(.degrees(-90))
    }.frame(width: diameter, height: diameter)
  }
}

struct ScanTimer: View {
  let elapsed: TimeInterval
  var body: some View {
    HStack(spacing: 8) {
      Circle().fill(HexStyle.rec).frame(width: 9, height: 9)
      Text(CapturePhase.time(elapsed)).font(.counter(.label))
    }.padding(.horizontal, 16).frame(minHeight: 44).cameraGlass()
      .accessibilityElement(children: .combine).accessibilityIdentifier("scan.timer")
  }
}

struct FrameTile: View {
  let count: Int
  let shutter: Bool
  var body: some View {
    RoundedRectangle(cornerRadius: HexStyle.small).fill(HexStyle.bg.opacity(0.55))
      .frame(width: 56, height: 56)
      .overlay(RoundedRectangle(cornerRadius: HexStyle.small).strokeBorder(HexStyle.ink.opacity(0.3), lineWidth: 1.5))
      .overlay {
        if shutter { Image(systemName: "camera.shutter.button.fill").offset(y: -6) }
      }
      .overlay(alignment: .bottomTrailing) {
        Text("\(count)").font(.counter(.caption)).padding(.vertical, 2).padding(.horizontal, 6)
          .background(HexStyle.bg, in: RoundedRectangle(cornerRadius: HexStyle.small)).padding(4)
      }
  }
}

struct RecordMark: View {
  var size: CGFloat = 88
  var stopping = false
  var busy = false
  var body: some View {
    Circle().strokeBorder(HexStyle.ink, lineWidth: 3)
      .frame(width: size, height: size)
      .overlay {
        if busy {
          ProgressView().controlSize(.large).tint(HexStyle.ink)
        } else if stopping {
          RoundedRectangle(cornerRadius: HexStyle.small).fill(HexStyle.rec).frame(width: 58, height: 58)
            .overlay { Text("Stop").font(.instrument(.body, strong: true)).foregroundStyle(HexStyle.bg) }
        } else {
          let diameter: CGFloat = size == 88 ? 72 : size == 56 ? 38 : 30
          Circle().fill(HexStyle.ink).frame(width: diameter, height: diameter)
            .overlay {
              Text("Record").font(.instrument(.body, strong: true)).lineLimit(1)
                .minimumScaleFactor(0.7).foregroundStyle(HexStyle.bg)
            }
        }
      }.contentShape(Circle())
  }
}

struct QualityGlyph: Shape {
  let quality: ScanQuality
  func path(in rect: CGRect) -> Path {
    let points: [(CGFloat, CGFloat, CGFloat)]
    switch quality {
    case .fast: points = [(8,9,3), (16,14,3)]
    case .high: points = [(6,8,2.5), (14,6,2), (10,14,3), (18,15,2.5)]
    case .max:
      points = [(5,6,2), (12,5,1.6), (19,7,2), (8,12,2.4), (16,12,2.4),
        (5,18,1.8), (12,18,2.2), (19,18,1.8)]
    }
    var path = Path()
    let scale = rect.width / 24
    for (x, y, r) in points {
      path.addEllipse(in: CGRect(x: (x-r)*scale, y: (y-r)*scale,
        width: 2*r*scale, height: 2*r*scale))
    }
    return path
  }
}

struct ScanModePill: View {
  @Binding var mesh: Bool
  var body: some View {
    HStack(spacing: 0) {
      segment(false)
      segment(true)
    }.padding(4).cameraGlass().buttonStyle(.plain)
      .sensoryFeedback(.selection, trigger: mesh)
  }
  private func segment(_ value: Bool) -> some View {
    Button { mesh = value } label: {
      HStack(spacing: 6) {
        if value { Image(systemName: "cube").font(.system(size: 14)) }
        else { QualityGlyph(quality: .high).frame(width: 15, height: 15) }
        Text(value ? "Mesh" : "Scan").font(.instrument(.caption, strong: true))
          .lineLimit(1).minimumScaleFactor(0.75)
      }.padding(.horizontal, 16).frame(minHeight: 44)
        .background(mesh == value ? HexStyle.ink : Color.clear, in: Capsule())
        .foregroundStyle(mesh == value ? HexStyle.bg : HexStyle.mute)
        .contentShape(Capsule())
    }.accessibilityAddTraits(mesh == value ? .isSelected : [])
      .accessibilityIdentifier(value ? "mode.mesh" : "mode.splat")
  }
}
