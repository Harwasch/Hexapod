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
      .simultaneousGesture(DragGesture(minimumDistance: 12).onEnded { value in
        if value.translation.height > 24 { close() }
      })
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
                .accessibilityLabel(still.picture.name)
                .accessibilityValue(still.picture.date.formatted(date: .abbreviated, time: .shortened))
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
          Text(still.picture.caption(now: LaunchMode.current.date(), large: large)).font(.counter(.caption))
        }.lineLimit(large ? nil : 1).minimumScaleFactor(0.75)
          .foregroundStyle(HexStyle.ink).padding(large ? 7 : 5).frame(maxWidth: .infinity, alignment: .leading).background(.black.opacity(0.6))
      }
      .clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
  }
}

struct PlaceDock: View {
  let canScan, hasPictures: Bool
  let cameras, scan: () -> Void

  var body: some View {
    ZStack {
      if hasPictures {
        Button(action: cameras) {
          VStack(spacing: 5) {
            Image(systemName: "video").font(.system(size: 21))
            Text("Cameras").font(.instrument(.caption))
          }.frame(minWidth: 68, minHeight: 58).contentShape(Rectangle())
        }.accessibilityIdentifier("place.cameras")
          .frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 16)
      }
      if canScan { PlaceScanButton(scan: scan) }
    }.frame(maxWidth: .infinity).padding(.bottom, 16)
  }
}
