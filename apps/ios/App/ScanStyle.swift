import LiveLink
import SwiftUI

extension HexStyle {
  static let shade = Color(red: 5 / 255, green: 9 / 255, blue: 10 / 255)
  static let sheet = Color(red: 16 / 255, green: 24 / 255, blue: 26 / 255)
  static let soft = Color(red: 214 / 255, green: 224 / 255, blue: 221 / 255)
  static let lilac = Color(red: 194 / 255, green: 181 / 255, blue: 1)
}

extension Font {
  static func inter(_ size: CGFloat, _ weight: Font.Weight = .semibold) -> Font {
    .custom("InterVariable", size: size, relativeTo: .body).weight(weight)
  }
  static func counter(_ size: CGFloat) -> Font {
    .custom("HexMono-Medium", size: size, relativeTo: .body)
  }
}

private struct PlaceTitle: ViewModifier {
  @ScaledMetric private var size: CGFloat
  init(_ size: CGFloat) { _size = ScaledMetric(wrappedValue: size) }
  func body(content: Content) -> some View {
    content.font(.system(size: size, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.7)
  }
}

extension View {
  func placeTitle(_ size: CGFloat) -> some View {
    modifier(PlaceTitle(size))
  }
  func cameraGlass(_ alpha: Double = 0.55) -> some View {
    background(HexStyle.shade.opacity(alpha), in: Capsule())
      .background(.ultraThinMaterial.opacity(0.35), in: Capsule())
  }
  func scanSheet(_ opacity: Double) -> some View {
    padding(20).background(HexStyle.sheet.opacity(opacity), in: RoundedRectangle(cornerRadius: 32))
      .frame(maxWidth: 460).padding(.horizontal, 12).padding(.bottom, 28)
      .foregroundStyle(.white).buttonStyle(.plain)
  }
  func panelAction() -> some View {
    font(.inter(16)).lineLimit(1).minimumScaleFactor(0.75)
      .frame(maxWidth: .infinity, minHeight: 56)
      .background(HexStyle.panel, in: RoundedRectangle(cornerRadius: 18))
  }
}

struct RoundIcon: View {
  let symbol: String
  var solid = false
  var size: CGFloat = 18
  var body: some View {
    Image(systemName: symbol).font(.system(size: size, weight: .medium))
      .foregroundStyle(.white).frame(width: 44, height: 44)
      .background {
        if solid { Circle().fill(HexStyle.panel) }
        else { Color.clear.cameraGlass(0.5) }
      }.contentShape(Circle())
  }
}

struct SimulatedTag: View {
  var body: some View {
    Text("Simulated").font(.inter(11)).foregroundStyle(.white)
      .padding(.horizontal, 9).padding(.vertical, 5).cameraGlass()
  }
}

struct LiveBadge: View {
  var compact = false
  var tinted = false
  @Environment(\.accessibilityReduceMotion) private var reduced
  var body: some View {
    HStack(spacing: 6) {
      Circle().fill(HexStyle.teal).frame(width: 7, height: 7)
        .phaseAnimator([false, true]) { dot, dim in
          dot.opacity(dim && !reduced && !LaunchMode.current.isUITest ? 0.35 : 1)
        } animation: { _ in
          reduced || LaunchMode.current.isUITest ? nil : .easeInOut(duration: 0.8)
        }
      Text("LIVE").tracking(0.48).font(.inter(12))
    }.padding(.horizontal, compact ? 10 : 12).frame(minHeight: compact ? 28 : 32)
      .foregroundStyle(tinted ? HexStyle.teal : .white)
      .background {
        if tinted { Capsule().fill(HexStyle.teal.opacity(0.14)) }
        else { Color.clear.cameraGlass() }
      }
  }
}

struct ScanArc: View {
  let fraction: Double
  var diameter: CGFloat = 16
  var stroke: CGFloat = 3
  var color = HexStyle.amber
  var body: some View {
    ZStack {
      Circle().stroke(.white.opacity(0.15), lineWidth: stroke)
      Circle().trim(from: 0, to: CGFloat(min(1, max(0, fraction))))
        .stroke(color, style: StrokeStyle(lineWidth: stroke, lineCap: .round))
        .rotationEffect(.degrees(-90))
    }.frame(width: diameter, height: diameter)
  }
}

struct RecordMark: View {
  var size: CGFloat = 88
  var stopping = false
  var body: some View {
    Circle().strokeBorder(.white, lineWidth: size == 88 ? 5 : 4)
      .frame(width: size, height: size)
      .overlay {
        if stopping {
          RoundedRectangle(cornerRadius: 8).fill(HexStyle.red).frame(width: 32, height: 32)
        } else {
          let diameter: CGFloat = size == 88 ? 66 : size == 56 ? 38 : 30
          Circle().fill(HexStyle.red).frame(width: diameter, height: diameter)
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
  var compact = false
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
        if !compact {
          if value { Image(systemName: "cube").font(.system(size: 14)) }
          else { QualityGlyph(quality: .high).frame(width: 15, height: 15) }
        }
        Text(value ? "Mesh" : "Splat").font(.inter(compact ? 13 : 14))
          .lineLimit(1).minimumScaleFactor(0.75)
      }.padding(.horizontal, compact ? 14 : 16).frame(minHeight: compact ? 34 : 36)
        .background(mesh == value ? Color.white : Color.clear, in: Capsule())
        .foregroundStyle(mesh == value ? HexStyle.background : HexStyle.soft)
        .contentShape(Capsule())
    }.accessibilityAddTraits(mesh == value ? .isSelected : [])
      .accessibilityIdentifier(value ? "mode.mesh" : "mode.splat")
  }
}
