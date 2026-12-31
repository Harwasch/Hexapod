#if os(iOS) && canImport(MetalKit)
  import DroneKit
  import SwiftUI
  import UIKit

  extension RoomViewpoint {
    /// A screen point on the floor plan. Only for the view from straight above.
    func plan(_ p: CGPoint) -> PlanPoint {
      let x = (p.x - size.width * anchor.x) / sampleScale
      let z = (p.y - originY) / sampleScale
      return PlanPoint(
        centre.x + x * cos(yaw) + z * sin(yaw), centre.z + z * cos(yaw) - x * sin(yaw))
    }
  }

  /// Outlines exactly as they go to the guard, with the band their own error leaves open.
  struct AreaArtwork: View {
    let scan, avoid: [AreaProposal]
    var mayFly = [AreaProposal]()
    var selected: Int?
    var walked = [PlanPoint]()
    let floor: Double
    let camera: RoomViewpoint
    var pins = true
    private let ink = MissionInk.ink
    private let warm = MissionInk.warm

    var body: some View {
      Canvas { context, _ in draw(&context) }.allowsHitTesting(false)
        .accessibilityElement().accessibilityLabel(
          (scan.map { "Scan " + $0.name } + avoid.map { "Avoid " + $0.name }).joined(
            separator: ", "))
    }
    private func point(_ p: PlanPoint) -> CGPoint { camera.project(World(p.x, floor, p.y)) }
    private func path(_ area: AreaProposal) -> Path {
      Path { p in
        p.addLines(area.outline.map(point))
        p.closeSubpath()
      }
    }
    private func draw(_ ctx: inout GraphicsContext) {
      for area in mayFly {
        ctx.stroke(
          path(area), with: .color(ink.opacity(0.8)), style: StrokeStyle(lineWidth: 1, dash: [3, 3])
        )
      }
      for (i, area) in (scan + avoid).enumerated() {
        let avoided = i >= scan.count
        let color = avoided ? warm : ink
        let shape = path(area)
        if !avoided { ctx.fill(shape, with: .color(ink.opacity(selected == i ? 0.21 : 0.1))) }
        ctx.stroke(
          shape, with: .color(color.opacity(0.5)), lineWidth: 2 * area.error * camera.sampleScale)
        ctx.stroke(shape, with: .color(color), lineWidth: selected == i ? 2.4 : 1.6)
        if avoided {
          var clipped = ctx
          clipped.clip(to: shape)
          let b = shape.boundingRect
          for x in stride(from: b.minX, to: b.maxX + b.height, by: 9) {
            let line = Path {
              $0.addLines([CGPoint(x: x, y: b.minY), CGPoint(x: x - b.height * 0.84, y: b.maxY)])
            }
            clipped.stroke(line, with: .color(warm.opacity(0.74)), lineWidth: 2.4)
          }
        }
        if pins {
          let b = shape.boundingRect
          let p = CGPoint(x: b.midX, y: b.midY)
          let disk = Path(ellipseIn: CGRect(x: p.x - 12, y: p.y - 12, width: 24, height: 24))
          ctx.fill(disk, with: .color(.black.opacity(0.88)))
          ctx.stroke(disk, with: .color(color), lineWidth: 1.5)
          ctx.draw(
            Text(avoided ? "×" : String(i + 1)).font(MissionInk.face(15, true)).foregroundColor(
              color), at: p)
        }
      }
      ctx.stroke(Path { $0.addLines(walked.map(point)) }, with: .color(ink), lineWidth: 3)
    }
  }

  /// The plan over the room, seen from above: drag an edge, or drag out a new area.
  struct PlanEditor: View {
    @Bindable var console: DroneConsole
    @Binding var selected: Int
    let floor: Double
    let camera: RoomViewpoint
    @State private var moved = 0.0

    var body: some View {
      if let desk = console.desk {
        ZStack {
          AreaArtwork(
            scan: desk.reviewing || desk.step == .draw ? desk.plan.scan : [],
            avoid: desk.plan.avoid, mayFly: desk.plan.site.mayFly, selected: selected,
            walked: desk.walked.points, floor: floor, camera: camera)
          if desk.step == .draw {
            Color.clear.contentShape(Rectangle()).gesture(
              DragGesture(minimumDistance: 12).onChanged { value in
                let a = value.startLocation
                let b = value.location
                let ring = [a, CGPoint(x: b.x, y: a.y), b, CGPoint(x: a.x, y: b.y)].map(camera.plan)
                _ = console.desk?.plan.outline(ring, source: .drawn)
              })
          }
          if desk.reviewing, let area { handles(area) }
        }
      }
    }
    private var area: AreaProposal? {
      guard let plan = console.desk?.plan else { return nil }
      let all = plan.scan + plan.avoid
      return all.indices.contains(selected) ? all[selected] : nil
    }
    @ViewBuilder private func handles(_ area: AreaProposal) -> some View {
      let closed = area.outline.first == area.outline.last
      let ring = Array(area.outline.dropLast(closed ? 1 : 0))
      // A walked or found edge has no sides to hold. Those are drawn or walked again.
      if ring.count <= 8 {
        let points = ring.map { camera.project(World($0.x, floor, $0.y)) }
        let turn = points.indices.reduce(0.0) { sum, i in
          let a = points[i]
          let b = points[(i + 1) % points.count]
          return sum + a.x * b.y - b.x * a.y
        }
        ForEach(points.indices, id: \.self) { i in
          let a = points[i]
          let b = points[(i + 1) % points.count]
          let length = max(1, hypot(b.x - a.x, b.y - a.y))
          let sign = turn > 0 ? 1.0 : -1.0
          let out = CGPoint(x: sign * (b.y - a.y) / length, y: -sign * (b.x - a.x) / length)
          Capsule().fill(MissionInk.ink).frame(width: 32, height: 7).shadow(radius: 3)
            .rotationEffect(.radians(atan2(b.y - a.y, b.x - a.x)))
            .frame(width: 44, height: 44).contentShape(Rectangle())
            .gesture(
              DragGesture(coordinateSpace: .global).onChanged { value in
                let total =
                  (value.translation.width * out.x + value.translation.height * out.y)
                  / camera.sampleScale
                if console.desk?.plan.move(selected, edge: i, outward: total - moved) == true {
                  moved = total
                }
              }.onEnded { _ in moved = 0 }
            )
            .accessibilityElement().accessibilityLabel(area.name + " edge \(i + 1)")
            .accessibilityAdjustableAction { direction in
              console.desk?.plan.move(
                selected, edge: i, outward: direction == .increment ? 0.05 : -0.05)
            }
            .position(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
        }
      }
    }
  }

  struct PlanControls: View {
    @Bindable var console: DroneConsole
    @Binding var selected: Int
    let floor: Double
    let small: Bool
    @Environment(\.accessibilityReduceMotion) private var reduce
    private typealias Ink = MissionInk

    var body: some View {
      if let desk = console.desk {
        switch desk.step {
        case .mission, .listening, .thinking: entry(desk)
        case .unclear:
          Button("Draw edge") { console.desk?.draw() }.buttonStyle(MissionButton())
          Button("Walk edge") { console.desk?.walk() }.buttonStyle(MissionButton(primary: false))
        case .draw: Button("Review") { finish() }.buttonStyle(MissionButton())
        case .walk: Button("Finish") { finish() }.buttonStyle(MissionButton())
        case .review, .remaining: review(desk.plan)
        }
      }
    }
    private func finish() {
      selected = 0
      console.desk?.finish()
    }
    private func round(_ symbol: String, dark: Bool = false) -> some View {
      let width: CGFloat = small ? 46 : 52
      return Image(systemName: symbol).frame(width: width, height: width)
        .foregroundStyle(dark ? Ink.ink : Ink.bg).background(dark ? Ink.line : Ink.ink, in: Circle())
    }
    private func entry(_ desk: PlanDesk) -> some View {
      HStack(spacing: 8) {
        if desk.step == .listening {
          MissionWave().frame(maxWidth: .infinity)
          Button {
            console.heard()
          } label: {
            round("stop.fill")
          }.accessibilityLabel("Finish speaking")
        } else {
          TextField(
            "Scan request",
            text: Binding(get: { desk.words }, set: { console.desk?.words = $0 }),
            prompt: Text("Scan the room").foregroundColor(Ink.mute), axis: .vertical
          )
          .lineLimit(1...4).submitLabel(.send).onSubmit { console.submit() }
          .disabled(desk.step == .thinking)
          if desk.step == .thinking {
            if reduce { Image(systemName: "ellipsis") } else { ProgressView() }
          } else {
            Button {
              console.listen()
            } label: {
              round("mic", dark: !desk.words.isEmpty)
            }.accessibilityLabel("Speak mission")
            if !desk.words.isEmpty {
              Button {
                console.submit()
              } label: {
                round("arrow.up")
              }.accessibilityLabel("Review request")
            }
          }
        }
      }.font(Ink.face(small ? 15 : 17)).padding(.leading, small ? 12 : 19).padding(.trailing, 10)
        .padding(.vertical, small ? 7 : 11)
        .background(Ink.panel, in: RoundedRectangle(cornerRadius: 20)).overlay(
          RoundedRectangle(cornerRadius: 20).strokeBorder(Ink.ink.opacity(0.22)))
    }
    private func adjust(_ step: Double, _ plan: FlightPlan) -> some View {
      Button {
        guard plan.height + step - floor >= 0.5 else { return }
        console.desk?.plan.raise(step)
      } label: {
        Text(step < 0 ? "−" : "+").font(Ink.face(24)).frame(width: 44, height: 44).background(
          Ink.panel, in: Circle())
      }.disabled(step < 0 ? plan.height + step - floor < 0.5 : plan.height >= plan.site.ceiling)
        .accessibilityLabel(step < 0 ? "Lower height limit" : "Raise height limit")
    }
    @ViewBuilder private func review(_ plan: FlightPlan) -> some View {
      let all = plan.scan + plan.avoid
      ScrollView(.horizontal, showsIndicators: false) {
        HStack(spacing: 6) {
          ForEach(all.indices, id: \.self) { i in
            let avoided = i >= plan.scan.count
            Button {
              selected = i
            } label: {
              HStack(spacing: 5) {
                Text(avoided ? "×" : String(i + 1)).font(Ink.face(13)).frame(width: 19, height: 19)
                  .overlay(Circle().stroke())
                Text(all[i].name)
              }.padding(.vertical, 4).padding(.horizontal, 12).frame(minHeight: 46).background(
                Ink.panel, in: RoundedRectangle(cornerRadius: 12)
              )
              .overlay(
                RoundedRectangle(cornerRadius: 12).strokeBorder(lineWidth: i == selected ? 1.5 : 0))
            }.foregroundStyle(avoided ? Ink.warm : Ink.ink)
              .accessibilityLabel((avoided ? "Avoid " : "Scan ") + all[i].name)
              .accessibilityAddTraits(i == selected ? .isSelected : [])
          }
        }.font(Ink.face(small ? 13 : 15))
      }
      HStack(spacing: 3) {
        adjust(-0.1, plan)
        Spacer()
        Text("\(plan.height - floor, format: .number.precision(.fractionLength(1))) m max")
          .monospacedDigit()
        Spacer()
        adjust(0.1, plan)
        if all.indices.contains(selected) {
          Spacer()
          Text("±\(all[selected].error, format: .number.precision(.fractionLength(0...2))) m")
            .foregroundStyle(Ink.mute)
        }
      }.font(Ink.face(small ? 13 : 15))
      Button("Confirm") { console.confirmPlan() }.buttonStyle(MissionButton())
    }
  }

  /// The question in flight. Every answer carries the outline drawn on this card.
  struct LiveQuestion: View {
    let console: DroneConsole
    let offer: FlightOffer
    let small: Bool
    private typealias Ink = MissionInk
    private var area: AreaProposal { offer.question.target.area }
    private var cost: Int { Int(offer.question.target.batteryPercent.rounded(.up)) }

    var body: some View {
      VStack(spacing: 0) {
        HStack {
          Text(offer.question.text).font(Ink.face(17, true)).lineLimit(2).minimumScaleFactor(0.85)
          Spacer()
          MissionWave(small: true)
        }.frame(minHeight: 30)
        HStack(spacing: 5) {
          map
          if let picture = offer.picture?.cgImage {
            Color.clear.overlay {
              Image(decorative: picture, scale: 1).resizable().scaledToFill()
            }.clipped()
          }
        }.frame(height: small ? 48 : 76).clipShape(RoundedRectangle(cornerRadius: 12)).padding(
          .top, small ? 2 : 7)
        HStack {
          Text(area.name)
          Spacer()
          Text("\(cost)% battery").foregroundStyle(Ink.mute)
        }.padding(.top, small ? 4 : 9).padding(.bottom, small ? 7 : 12)
        HStack(spacing: 10) {
          Button("Not now") { console.answer(.notNow, offer) }.buttonStyle(
            MissionButton(primary: false, height: small ? 44 : 50)
          )
          .accessibilityInputLabels(["Not now", "No"])
          Button("Scan it too") { console.answer(.scan, offer) }.buttonStyle(
            MissionButton(height: small ? 44 : 50)
          )
          .accessibilityInputLabels(["Scan it too", "Yes"])
        }
        Button("Don’t ask") { console.answer(.dontAsk, offer) }.frame(minHeight: 44)
          .foregroundStyle(Ink.mute)
      }.font(Ink.face()).padding(.horizontal, small ? 10 : 14).padding(.top, small ? 6 : 12)
        .background(Ink.panel.opacity(0.96), in: RoundedRectangle(cornerRadius: 20))
        .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(.white.opacity(0.14)))
        .accessibilityElement(children: .contain)
        .onAppear {
          UIAccessibility.post(
            notification: .announcement,
            argument: "\(offer.question.text) \(area.name), \(cost) percent battery.")
        }
    }
    private var map: some View {
      GeometryReader { proxy in
        let camera = overhead(proxy.size)
        ZStack {
          DroneDollhouse(points: console.points, revision: console.revision, camera: camera)
          Color.black.opacity(0.525)
          AreaArtwork(
            scan: [area], avoid: [], floor: console.room?.floor ?? 0, camera: camera, pins: false)
        }.clipped()
      }.accessibilityElement().accessibilityLabel(area.name + " highlighted on map")
    }
    /// The whole room with the asked area inside it.
    private func overhead(_ size: CGSize) -> RoomViewpoint {
      let points = area.outline + (console.room?.space.outline ?? [])
      let x = points.map(\.x)
      let z = points.map(\.y)
      let low = PlanPoint(x.min() ?? 0, z.min() ?? 0)
      let high = PlanPoint(x.max() ?? 1, z.max() ?? 1)
      let scale = min(
        (size.width - 4) / max(0.1, high.x - low.x), (size.height - 4) / max(0.1, high.y - low.y))
      return RoomViewpoint(
        size: size,
        centre: World((low.x + high.x) / 2, console.room?.floor ?? 0, (low.y + high.y) / 2),
        sampleScale: max(0.1, scale), yaw: 0, overhead: true, fraction: 1)
    }
  }
#endif
