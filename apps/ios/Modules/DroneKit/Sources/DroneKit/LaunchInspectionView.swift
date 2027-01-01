import Foundation

public extension LaunchInspection.State {
  var line: String? {
    switch self {
    case .inspect: return nil
    case .stepBack: return "Step back"
    case .confirm: return "Air above clear?"
    case .waiting: return "Confirmed"
    case .blocked: return "Clear this and repeat"
    case .restart: return "Scan again"
    }
  }
}

#if canImport(SwiftUI)
import SwiftUI

/// Overlay an AR camera preview. Rebuild the value on each camera update.
/// project takes a world-space target and viewport, including display rotation
/// and cropping. Return nil behind the camera. No app entry point enables this.
public struct LaunchInspectionView: View {
  let column: LaunchColumn
  let trail, remaining, objections: [SIMD3<Double>]
  let inspection: LaunchInspection
  let current: () -> LaunchReviewContext
  let clock: () -> Double
  let project: (SIMD3<Double>, CGSize) -> CGPoint?
  let onResponse: (LaunchResponse) -> Void

  public init(_ inspection: LaunchInspection, objections: [SIMD3<Double>],
    current: @escaping () -> LaunchReviewContext, clock: @escaping () -> Double,
    project: @escaping (SIMD3<Double>, CGSize) -> CGPoint?,
    onResponse: @escaping (LaunchResponse) -> Void) {
    self.inspection = inspection
    self.column = inspection.context.column
    self.trail = inspection.path.map { inspection.context.column.pad + $0 }
    self.remaining = inspection.missing.map { inspection.context.column.pad + inspection.points[$0] }
    self.objections = objections
    self.current = current
    self.clock = clock
    self.project = project
    self.onResponse = onResponse
  }

  public var body: some View {
    TimelineView(.periodic(from: .now, by: 0.1)) { _ in
      let state = displayState()
      ZStack(alignment:.bottom) {
        Canvas { context, size in
          func line(_ points: [SIMD3<Double>]) -> Path {
            var p = Path()
            var drawing = false
            for point in points {
              guard let xy = project(point,size) else { drawing = false; continue }
              if drawing { p.addLine(to: xy) } else { p.move(to: xy) }
              drawing = true
            }
            return p
          }
          let a = column.halfWidth
          let rim: [SIMD3<Double>] = [[-a,0,-a],[a,0,-a],[a,0,a],[-a,0,a],[-a,0,-a]]
          let base = rim.map { column.pad+$0 }
          let cap = base.map { $0+SIMD3(0,column.top,0) }
          for outline in [base,cap]+zip(base,cap).map({ [$0.0,$0.1] }) {
            context.stroke(line(outline),with:.color(.white.opacity(0.8)),
              style:StrokeStyle(lineWidth:1.5,dash:[6,4]))
          }
          let track = line(trail)
          context.stroke(track,with:.color(.black.opacity(0.48)),lineWidth:7)
          context.stroke(track,with:.color(.cyan),lineWidth:4)
          let blocked = !objections.isEmpty
          for point in blocked ? objections : remaining {
            guard let p = project(point,size) else { continue }
            let r: CGFloat = blocked ? 10 : 3
            let dot = Path(ellipseIn:CGRect(x:p.x-r,y:p.y-r,width:2*r,height:2*r))
            context.fill(dot,with:.color(blocked ? .red : .orange.opacity(0.75)))
            if blocked { context.stroke(dot,with:.color(.white),lineWidth:2) }
          }
        }
        .allowsHitTesting(false)
        if let text = state.line {
          if state == .confirm {
            Button(text) {
              if displayState() == .confirm, let answer = inspection.confirm(current(),at:clock()) {
                onResponse(answer)
              }
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .padding()
          } else {
            Text(text).lineLimit(1).padding().background(.ultraThinMaterial,in:Capsule()).padding()
          }
        }
      }
    }
  }

  private func displayState() -> LaunchInspection.State {
    if !objections.isEmpty { inspection.invalidate(.objection) }
    if current() != inspection.context { inspection.invalidate(.missionChanged) }
    return inspection.state(at:clock())
  }
}
#endif
