import Combine
import UIKit
import SwiftUI

/// The matched place with the new scan drawn over it. A weak fit waits for
/// Join or New; a strong fit (`autoJoin`) joins on its own after a short beat.
struct PlaceChoice: View {
  let thumbnail: UIImage?
  let overlay: UIImage?
  let name: String
  let autoJoin: Double?
  let choose: (Bool) -> Void
  @State private var fraction = LaunchMode.current.isUITest ? 0.62 : 1.0
  @State private var voiceOver = UIAccessibility.isVoiceOverRunning

  var body: some View {
    VStack(spacing: 16) {
      HexStyle.panel.aspectRatio(4 / 3, contentMode: .fit)
        .overlay {
          if let thumbnail { Image(uiImage: thumbnail).resizable().scaledToFill() }
        }
        .overlay {
          if let overlay { Image(uiImage: overlay).resizable().scaledToFill().opacity(0.5) }
        }
        .clipShape(RoundedRectangle(cornerRadius: 20))
        .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(HexStyle.teal, lineWidth: 3))
        .accessibilityLabel(name)
      HStack(spacing: 12) {
        Button { choose(true) } label: {
          Label("Join", systemImage: "checkmark").frame(maxWidth: .infinity, minHeight: 48)
            .foregroundStyle(HexStyle.background)
            .background(HexStyle.teal, in: Capsule())
        }.accessibilityLabel("Join \(name)").accessibilityIdentifier("place.join")
        Button { choose(false) } label: {
          Label("New", systemImage: "plus").frame(maxWidth: .infinity, minHeight: 48)
            .background(Capsule().strokeBorder(.white.opacity(0.35), lineWidth: 2))
        }.accessibilityIdentifier("place.new")
      }.font(.inter(16))
      if let autoJoin, !voiceOver {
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
              fraction = max(0, 1 - Date().timeIntervalSince(start) / autoJoin)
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
