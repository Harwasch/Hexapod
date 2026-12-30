import CoreLocation
import SwiftUI
import UIKit

/// Before Scan: one tap picks a recent place (nearest first by GPS) or New place.
@MainActor struct ScanPlacePicker: View {
  let pick: (UUID?, String?) -> Void
  @Environment(\.dismiss) private var dismiss
  @State private var places: [PlacePickEntry] = []
  @State private var all: [PlacePickEntry] = []
  @State private var location = CLLocationManager()

  var body: some View {
    ScrollView {
      VStack(spacing: 10) {
        row(id: "picker.new", name: "New place") {
          Image(systemName: "plus").font(.title2).foregroundStyle(HexStyle.ink)
        } action: { choose(nil, nil) }
        ForEach(Array(places.enumerated()), id: \.element.id) { index, place in
          row(id: "picker.place.\(index)", name: place.name) {
            PickerThumbnail(directory: place.thumbnail)
          } action: { choose(place.id, place.name) }
        }
      }.padding(20)
    }
    .presentationDetents([.medium, .large])
    .preferredColorScheme(.dark).buttonStyle(.plain)
    .accessibilityElement(children: .contain).accessibilityIdentifier("picker.screen")
    .task { await load() }
    .task {
      guard !LaunchMode.current.isUITest else { return }
      if location.authorizationStatus == .notDetermined { location.requestWhenInUseAuthorization() }
      defer { location.stopUpdatingLocation() }
      // Re-sort as the fix arrives; stop once a usable one is in.
      for _ in 0..<15 where !Task.isCancelled {
        if [.authorizedWhenInUse, .authorizedAlways].contains(location.authorizationStatus) {
          location.startUpdatingLocation()
          if let fix = location.location, (0...150).contains(fix.horizontalAccuracy) {
            places = PlacePickEntry.ordered(all, latitude: fix.coordinate.latitude,
              longitude: fix.coordinate.longitude)
            return
          }
        }
        do { try await Task.sleep(for: .seconds(1)) } catch { return }
      }
    }
  }

  private func choose(_ id: UUID?, _ name: String?) {
    pick(id, name)
    dismiss()
  }

  private func row<Icon: View>(id: String, name: String, @ViewBuilder icon: () -> Icon,
    action: @escaping () -> Void) -> some View {
    Button(action: action) {
      HStack(spacing: 14) {
        icon().frame(width: 56, height: 56)
          .background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.small))
          .clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
        Text(name).font(.instrument(.label, strong: true)).lineLimit(1)
        Spacer(minLength: 0)
      }.padding(10).frame(maxWidth: .infinity, minHeight: 76)
        .background(HexStyle.up.opacity(0.6), in: RoundedRectangle(cornerRadius: HexStyle.large))
        .contentShape(Rectangle())
    }.accessibilityIdentifier(id).accessibilityLabel(name)
  }

  private func load() async {
    let root = CaptureRow.root
    let base = root.deletingLastPathComponent()
    let configuration = ServiceConfiguration(defaults: .standard)
    let entries = await Task.detached(priority: .userInitiated) { () -> [PlacePickEntry] in
      let rows = (try? CaptureInventory.list(at: root, forPlaces: true).map(CaptureRow.init)) ?? []
      let history = LaunchMode.current.isUITest ? [] : PhoneHistoryCache.load(in: base, for: configuration)
      return ScanPlace.grouped(rows, history: history).compactMap { place -> PlacePickEntry? in
        guard case .scene(let id) = place.id else { return nil }
        let latest = place.scans.first { !$0.local.interrupted } ?? place.latest
        let fix = place.scans.lazy.compactMap { $0.local.manifest?.location }.first { $0.isValid }
        return PlacePickEntry(id: id, name: place.name, latitude: fix?.lat, longitude: fix?.lon,
          date: place.date, thumbnail: latest?.local.directory)
      }
    }.value
    all = entries
    places = PlacePickEntry.ordered(entries, latitude: nil, longitude: nil)
  }
}

@MainActor private struct PickerThumbnail: View {
  let directory: URL?
  @State private var image: UIImage?
  var body: some View {
    ZStack {
      if let image {
        Image(uiImage: image).resizable().scaledToFill()
      } else {
        ScanSymbol.pin.icon(18).foregroundStyle(HexStyle.ink)
      }
    }.task(id: directory) {
      guard let directory else { return }
      image = await CapturePreview.image(directory: directory)
    }
  }
}
