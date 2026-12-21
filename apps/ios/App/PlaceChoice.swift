import Combine
import UIKit
import SwiftUI

struct PlaceChoice: View {
  let thumbnail: UIImage?
  let name: String
  let choose: (Bool) -> Void
  @AppStorage(ScanPreferences.join) private var autoJoin = true
  @State private var fraction = LaunchMode.current.isUITest ? 0.62 : 1.0
  @State private var voiceOver = UIAccessibility.isVoiceOverRunning

  var body: some View {
    VStack(spacing: 16) {
      HStack(alignment: .top, spacing: 12) {
        Button { choose(true) } label: {
          VStack(spacing: 10) {
            HexStyle.panel.aspectRatio(1, contentMode: .fit)
              .overlay {
                if let thumbnail { Image(uiImage: thumbnail).resizable().scaledToFill() }
              }.clipShape(RoundedRectangle(cornerRadius: 20))
              .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(HexStyle.teal, lineWidth: 3))
              .overlay(alignment: .topTrailing) {
                Image(systemName: "checkmark").font(.system(size: 13, weight: .bold))
                  .foregroundStyle(HexStyle.background).frame(width: 28, height: 28)
                  .background(HexStyle.teal, in: Circle()).padding(13)
              }
            Text(name).lineLimit(1).minimumScaleFactor(0.65)
          }
        }.accessibilityLabel("Use \(name)").accessibilityIdentifier("place.join")
        Button { choose(false) } label: {
          VStack(spacing: 10) {
            RoundedRectangle(cornerRadius: 20)
              .strokeBorder(.white.opacity(0.35), style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
              .aspectRatio(1, contentMode: .fit)
              .overlay { Image(systemName: "plus").font(.system(size: 26, weight: .medium)) }
              .contentShape(Rectangle())
            Text("New")
          }
        }.accessibilityIdentifier("place.new")
      }.font(.inter(16))
      if autoJoin && !voiceOver {
        Capsule().fill(.white.opacity(0.12)).frame(height: 4)
          .overlay(alignment: .leading) {
            GeometryReader { proxy in
              Capsule().fill(HexStyle.teal).frame(width: proxy.size.width * CGFloat(fraction))
            }
          }.accessibilityHidden(true)
          .task {
            guard !LaunchMode.current.isUITest else { return }
            let start = Date()
            while !Task.isCancelled {
              fraction = max(0, 1 - Date().timeIntervalSince(start) / 6)
              if fraction == 0 { choose(true); return }
              do { try await Task.sleep(for: .milliseconds(50)) } catch { return }
            }
          }
      }
    }.scanSheet(0.94)
      .onReceive(NotificationCenter.default.publisher(for: UIAccessibility.voiceOverStatusDidChangeNotification)) { _ in
        voiceOver = UIAccessibility.isVoiceOverRunning
      }
  }
}
