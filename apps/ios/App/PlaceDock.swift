import Foundation
import ImageIO
import SwiftUI
import UIKit

struct CameraStill: Identifiable {
  let picture: CameraPicture
  let image: UIImage
  var id: UUID { picture.id }

  static func load(_ picture: CameraPicture, from feed: PlaceFeed) async throws -> Self {
    let (bytes, response) = try await URLSession.shared.data(
      for: feed.preview(picture), delegate: PhoneReads.Redirects())
    try Task.checkCancellation()
    let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
      kCGImageSourceThumbnailMaxPixelSize: 480, kCGImageSourceShouldCacheImmediately: true]
    guard (response as? HTTPURLResponse)?.statusCode == 200,
      let data = CameraPicture.jpeg(bytes),
      let source = CGImageSourceCreateWithData(data as CFData, nil),
      let pixels = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    else { throw URLError(.cannotDecodeContentData) }
    let turns: [UIImage.Orientation] = [.up, .right, .down, .left]
    return CameraStill(picture: picture, image: UIImage(cgImage: pixels, scale: 1, orientation: turns[picture.turns]))
  }
}

struct PanelGrip: View {
  let close: () -> Void
  var body: some View {
    Button(action: close) {
      Capsule().fill(HexStyle.mute).frame(width: 38, height: 3)
        .frame(maxWidth: .infinity, minHeight: 44).contentShape(Rectangle())
    }.accessibilityLabel("Close").accessibilityIdentifier("place.grip")
  }
}

struct CameraTray: View {
  let stills: [CameraStill]
  @Binding var route: PlaceRoute

  var body: some View {
    VStack(spacing: 0) {
      PanelGrip { route.closePanel() }
      if case .picture(let id) = route.panel, let still = stills.first(where: { $0.id == id }) {
        card(still, large: true)
      } else {
        ScrollView(.horizontal, showsIndicators: false) {
          HStack(spacing: 10) {
            ForEach(stills) { still in
              Button { route.panel = .picture(still.id) } label: { card(still, large: false) }
                .accessibilityIdentifier("place.picture.\(still.id)")
            }
          }
        }
      }
    }.padding(.horizontal, 14).padding(.bottom, 14).background(HexStyle.up)
      .overlay(alignment: .top) { HexStyle.line.frame(height: 1) }
  }

  private func card(_ still: CameraStill, large: Bool) -> some View {
    HexStyle.bg.frame(width: large ? nil : 134, height: large ? 260 : 84)
      .overlay {
        if large { Image(uiImage: still.image).resizable().scaledToFit() }
        else { Image(uiImage: still.image).resizable().scaledToFill() }
      }
      .overlay(alignment: .bottomLeading) {
        VStack(alignment: .leading, spacing: 1) {
          Text(still.picture.name).font(.instrument(.caption, strong: true))
          Text(still.picture.date.formatted(date: .abbreviated, time: .shortened)).font(.counter(.caption))
        }.padding(7).frame(maxWidth: .infinity, alignment: .leading).background(.black.opacity(0.6))
      }
      .clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
  }
}

struct PlaceDock: View {
  let canScan, hasPictures: Bool
  let cameras, scan: () -> Void

  var body: some View {
    HStack(spacing: 28) {
      if hasPictures {
        Button(action: cameras) {
          VStack(spacing: 5) {
            Image(systemName: "video").font(.system(size: 21))
            Text("Cameras").font(.instrument(.caption))
          }.frame(minWidth: 68, minHeight: 58).contentShape(Rectangle())
        }.accessibilityIdentifier("place.cameras")
      }
      if canScan { PlaceScanButton(scan: scan) }
    }.frame(maxWidth: .infinity).padding(.bottom, 16)
  }
}

/// A week of actual visit starts. Empty parts of the week stay empty.
struct VisitTrace: View {
  let entries: [PlaceEntry]
  let open: () -> Void
  var body: some View {
    let end = Date()
    let start = Calendar.current.date(byAdding: .day, value: -7, to: end) ?? end
    Button(action: open) {
      VStack(spacing: 2) {
        HStack {
          Text(start.formatted(.dateTime.month(.abbreviated).day()))
          Spacer()
          Text(end.formatted(.dateTime.month(.abbreviated).day()))
        }.font(.counter(.caption)).foregroundStyle(HexStyle.mute)
        GeometryReader { geometry in
          HexStyle.line.frame(height: 1).offset(y: 22)
          ForEach(entries) { entry in
            if entry.date >= start && entry.date <= end {
              let fraction = entry.date.timeIntervalSince(start) / max(1, end.timeIntervalSince(start))
              HexStyle.ink.frame(width: 2, height: 10)
                .offset(x: CGFloat(fraction) * (geometry.size.width - 2), y: 12)
            }
          }
        }.frame(height: 23)
      }.frame(minHeight: 44).contentShape(Rectangle())
    }.padding(.horizontal, 16).accessibilityLabel("Activity").accessibilityIdentifier("place.activity")
  }
}
