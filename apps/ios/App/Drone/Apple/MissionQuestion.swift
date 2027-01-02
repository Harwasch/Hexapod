#if os(iOS) && canImport(SwiftUI)
  import SwiftUI
  import UIKit

  enum QuestionChoice { case yes, no, mute, unanswered }

  struct FlightQuestionCard<Images: View>: View {
    let title: String
    let name: String
    let cost: Int
    let layout: FlightLayout
    var door = false
    let no, yes, mute: () -> Void
    @ViewBuilder var images: () -> Images

    var body: some View {
      let compact = layout.compact
      let tile: CGFloat = compact ? 34 : 56
      VStack(spacing: compact ? 6 : 10) {
        HStack(spacing: 10) {
          if !compact || door {
            images().frame(width: tile, height: tile)
              .clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
          }
          VStack(alignment: .leading, spacing: 3) {
            Text(door ? title : "Scan \(name) too?")
              .font(.custom("InstrumentSans-SemiBold", size: 20, relativeTo: .headline))
              .lineLimit(2).minimumScaleFactor(0.7)
            if !door && !compact { price }
          }.frame(maxWidth: .infinity, alignment: .leading)
          if compact && !door { price }
        }.frame(maxHeight: .infinity)
        HStack(spacing: 8) {
          answer("No", action: no).frame(width: layout.answerWidth)
            .accessibilityInputLabels(["No", "Not now"])
          answer("Yes", action: yes).frame(width: layout.answerWidth)
            .accessibilityInputLabels(["Yes", "Scan it too"])
          answer("Don’t ask", action: mute)
        }
      }.font(.instrument(.label, strong: true)).lineLimit(1).minimumScaleFactor(0.65)
        .padding(layout.cardPadding)
        .frame(width: layout.slot.width, height: layout.slot.height)
        .flightGlass().accessibilityElement(children: .contain)
        .accessibilityAction(named: "Yes") { yes() }
        .accessibilityAction(named: "No") { no() }
        .onAppear {
          UIAccessibility.post(notification: .announcement,
            argument: door ? title : "\(title) \(name), \(cost) percent battery.")
        }
    }

    private func answer(_ text: String, action: @escaping () -> Void) -> some View {
      Button(action: action) {
        Text(text).frame(maxWidth: .infinity, minHeight: layout.answerHeight)
          .background(HexStyle.ink.opacity(0.1), in: RoundedRectangle(cornerRadius: HexStyle.small))
          .overlay(RoundedRectangle(cornerRadius: HexStyle.small).strokeBorder(HexStyle.ink.opacity(0.35)))
          .contentShape(Rectangle())
      }
    }

    private var price: some View {
      Label(layout.compact ? "−\(cost)%" : "−\(cost)% battery", systemImage: "battery.50percent")
        .font(.counter(.body)).accessibilityLabel("\(cost) percent battery")
    }
  }

  struct AreaQuestion: View {
    var place: MissionPlace
    var layout: FlightLayout
    var reply: (QuestionChoice) -> Void
    var body: some View {
      FlightQuestionCard(
        title: "Scan this area too?", name: place.extra.name, cost: place.cost, layout: layout,
        no: { reply(.no) }, yes: { reply(.yes) }, mute: { reply(.mute) }
      ) {
        GeometryReader { proxy in
          let camera = RoomViewpoint(
            size: proxy.size, centre: place.picture, sampleScale: 65, yaw: 0.46,
            overhead: false, fraction: 1, pitch: 0.42)
          MissionSurface(place: place, camera: camera)
        }.accessibilityElement().accessibilityLabel(place.extra.name)
      }
    }
  }
#endif
