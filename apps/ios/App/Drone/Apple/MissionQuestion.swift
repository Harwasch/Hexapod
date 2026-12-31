#if os(iOS) && canImport(SwiftUI)
  import SwiftUI
  import UIKit

  enum QuestionChoice { case yes, no, mute, unanswered }

  struct QuestionFlight: View {
    let plan: ReviewPlan
    let elapsed: Double
    let focus: Double
    @Environment(\.accessibilityReduceMotion) private var reduce
    var body: some View {
      GeometryReader { proxy in
        let size = proxy.size
        let place = plan.place
        let time = min(1, elapsed / 13.5)
        let home = place.location(place.home)
        let pose = AircraftImage.demo(.explore, time: time * 6, home: home, from: nil)
        let floor = pose.point.z * place.slope
        let aircraft = AircraftImage(
          point: World(
            pose.point.x, floor + min(1.32, max(0, plan.height / place.units - floor) * 0.76),
            pose.point.z), bearing: pose.bearing)
        let phase = reduce ? 0 : elapsed / 1.2
        let yaw = 0.86 + 0.07 * sin(phase * 0.24) - 0.12 * pose.point.z
        let coverage = plan.nextBattery ? 0.63 + 0.37 * time : 0.63 * time
        let camera = RoomViewpoint(
          size: size, centre: aircraft.point, sampleScale: size.height * 0.202, yaw: yaw,
          overhead: false, fraction: 0.58 + 0.42 * coverage, pitch: 0.68,
          anchor: PlanPoint(0.435, 0.458 - focus * (size.height < 730 ? 0.165 : 0.104)))
        MissionSurface(place: place, camera: camera)
        LinearGradient(
          stops: [
            .init(color: MissionInk.bg.opacity(0.94), location: 0),
            .init(color: MissionInk.bg.opacity(0.58), location: 0.24),
            .init(color: MissionInk.bg.opacity(0.08), location: 0.42),
            .init(color: MissionInk.bg.opacity(0.13), location: 0.6),
            .init(color: MissionInk.bg.opacity(0.84), location: 0.83),
            .init(color: MissionInk.bg.opacity(0.98), location: 1),
          ], startPoint: .top, endPoint: .bottom)
        FlightArtwork(
          camera: camera, aircraft: aircraft, floor: floor, home: home, stage: .explore,
          preview: nil, phase: phase, boxOffset: 0
        )
        .mask(
          LinearGradient(
            colors: [.white.opacity(1 - focus), .white], startPoint: UnitPoint(x: 0, y: 0.15),
            endPoint: UnitPoint(x: 0, y: 0.26)))
        if focus == 0 { insetCamera(size, aircraft) }
      }.accessibilityHidden(true)
    }

    private func insetCamera(_ size: CGSize, _ aircraft: AircraftImage) -> some View {
      let small = size.height < 730
      let width: Double = small ? 112 : 144
      let tile = CGSize(width: width, height: width * 2 / 3)
      let camera = RoomViewpoint(
        size: tile, sampleScale: width * 0.625, yaw: aircraft.bearing,
        overhead: false, fraction: 1, eye: aircraft.point, pitch: 0.26)
      return MissionSurface(place: plan.place, camera: camera)
        .background(MissionInk.panel)
        .overlay(alignment: .topLeading) {
          HStack(spacing: 5) {
            Circle().fill(MissionInk.rgb(0x3fd0c9)).frame(width: 7, height: 7)
            Text("Live").font(MissionInk.face(13, true))
          }.padding(.vertical, 3).padding(.horizontal, 7).background(
            MissionInk.glass, in: Capsule()
          ).padding(6)
        }
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.25)))
        .position(
          x: size.width - 20 - width / 2, y: size.height * (small ? 0.71 : 0.73) - tile.height / 2)
    }
  }

  private struct QuestionAnswerStyle: ButtonStyle {
    var small: Bool
    @ScaledMetric(relativeTo: .body) private var labelSize: CGFloat = 17

    init(small: Bool) { self.small = small }

    func makeBody(configuration: Configuration) -> some View {
      let shape = RoundedRectangle(cornerRadius: 14)
      configuration.label
        .font(.custom("InstrumentSans-SemiBold", fixedSize: min(labelSize, small ? 21 : 25)))
        .lineLimit(1).minimumScaleFactor(0.85)
        .foregroundStyle(MissionInk.ink)
        .padding(.horizontal, small ? 2 : 7)
        .frame(maxWidth: .infinity, minHeight: small ? 44 : 50)
        .background(MissionInk.rgb(0x373b3a), in: shape)
        .overlay(shape.strokeBorder(MissionInk.rgb(0x868987)))
        .opacity(configuration.isPressed ? 0.74 : 1)
    }
  }

  struct AreaQuestion: View {
    var place: MissionPlace
    var small: Bool
    var reply: (QuestionChoice) -> Void
    typealias Ink = MissionInk
    var body: some View {
      VStack(spacing: 0) {
        HStack {
          Text("Scan this area too?").font(Ink.face(17, true)).lineLimit(1).minimumScaleFactor(0.8)
          Spacer()
          MissionWave(small: true)
        }.frame(minHeight: 30)
        HStack(spacing: 5) {
          tile(true)
          tile(false)
        }.frame(height: small ? 48 : 76).clipShape(RoundedRectangle(cornerRadius: 12)).padding(
          .top, small ? 2 : 7)
        HStack {
          Text(place.extra.name)
          Spacer()
          Text("\(place.cost)% battery").foregroundStyle(Ink.mute)
        }.padding(.top, small ? 4 : 9).padding(.bottom, small ? 7 : 12)
        HStack(spacing: 10) {
          Button("Not now") { reply(.no) }
            .accessibilityInputLabels(["Not now", "No"])
          Button("Scan it too") { reply(.yes) }
            .accessibilityInputLabels(["Scan it too", "Yes"])
        }.buttonStyle(QuestionAnswerStyle(small: small))
        Button("Don’t ask") { reply(.mute) }.frame(minHeight: 44).foregroundStyle(Ink.mute)
      }.padding(.horizontal, small ? 10 : 14).padding(.top, small ? 6 : 12)
        .background(Ink.panel.opacity(0.96), in: RoundedRectangle(cornerRadius: 20))
        .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(.white.opacity(0.14)))
        .accessibilityElement(children: .contain)
        .accessibilityAction(named: "Yes") { reply(.yes) }
        .accessibilityAction(named: "No") { reply(.no) }
        .onAppear {
          UIAccessibility.post(
            notification: .announcement,
            argument:
              "Scan this area too? \(place.extra.name), \(place.cost) percent battery. Listening for yes or no."
          )
        }
    }
    private func tile(_ map: Bool) -> some View {
      GeometryReader { proxy in
        let size = proxy.size
        let scale =
          map
          ? min((size.height - 4) / (2 * place.depth), (size.width - 4) / 5.2)
          : (place == .room ? 65.0 : place == .property ? 68.0 : 75.0)
        let camera = RoomViewpoint(
          size: size, centre: map ? .zero : place.picture, sampleScale: scale,
          yaw: map ? 0 : place == .property ? 0.18 : 0.46,
          overhead: map, fraction: 1, pitch: place == .property ? 0.27 : 0.42)
        ZStack {
          MissionSurface(place: place, camera: camera)
          if map {
            Color.black.opacity(0.525)
            let outline = Path { p in
              p.addLines(place.extra.ring().map { camera.project(place.location($0)) })
              p.closeSubpath()
            }
            outline.fill(.white.opacity(0.4))
            outline.stroke(Ink.ink, lineWidth: 2)
          }
        }.clipped()
      }.accessibilityElement().accessibilityLabel(
        place.extra.name + (map ? " highlighted on map" : " view"))
    }
  }
#endif
