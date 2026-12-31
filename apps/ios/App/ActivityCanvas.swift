import Foundation
import SwiftUI

/// Local visits use the same renderer, files and layer choices as Scans.
/// A request changes only at a visit boundary, never once per drag sample.
@MainActor struct ActivityCanvas: View {
  let place: ScanPlace
  let data: ActivityData
  let instant: Double
  let feed: PlaceFeed?
  let source: @MainActor (CaptureRow) -> ViewerSource?
  @Binding var displayed: PlaceViewer?
  @State private var swap = ActivitySwap()
  @State private var history: ActivityHistory?

  private var target: ActivityData.Visit? {
    guard var visit = data.visit(at: instant) else { return nil }
    if visit.local == nil, let scan = visit.scan, let history {
      let date = Date(timeIntervalSince1970: instant)
      if history.contains(date) {
        visit.version = history.version(scan: scan, at: date)
      }
    }
    return visit
  }

  var body: some View {
    ZStack {
      if target == nil {
        HexStyle.bg.overlay { Text("No scan").font(.instrument(.body)).foregroundStyle(HexStyle.mute) }
      }
      ForEach(swap.mounted, id: \.key) { visit in
        let row = place.scans.first { $0.id == visit.local }
        let visible = visit == swap.showing
        ActivityFrame(visit: visit, row: row, source: row.flatMap { source($0) }, feed: feed) { controls in
          guard visit == swap.pending else { return }
          swap.ready(visit)
          displayed = controls
        }
        .opacity(visible ? 1 : 0).allowsHitTesting(visible).accessibilityHidden(!visible)
      }
      if swap.pending != nil || historyQuery != nil { ProgressView() }
    }
    .onChange(of: request, initial: true) { _, next in
      swap.request(next)
      if next == nil { displayed = nil }
    }
    .task(id: historyQuery) {
      guard let date = historyQuery, let feed else { return }
      do {
        try await Task.sleep(for: .milliseconds(100))
        var range = try await feed.history(at: date)
        try Task.checkCancellation()
        if range.end == nil { range.start = date; range.end = date }
        history = range
      } catch {
        guard !Task.isCancelled else { return }
        history = ActivityHistory(start: date, end: date, elements: [])
      }
    }
  }

  private var request: ActivityData.Visit? {
    if historyQuery != nil { return swap.showing }
    return target
  }

  private var historyQuery: Date? {
    guard feed != nil, target?.local == nil, target?.scan != nil else { return nil }
    let date = Date(timeIntervalSince1970: instant)
    return history?.contains(date) == true ? nil : date
  }
}

@MainActor private struct ActivityFrame: View {
  let visit: ActivityData.Visit
  let row: CaptureRow?
  let source: ViewerSource?
  let feed: PlaceFeed?
  let ready: (PlaceViewer) -> Void
  @State private var controls = PlaceViewer()
  @State private var started = false

  var body: some View {
    ZStack {
      HexStyle.bg
      if started {
        if let row, !row.saving && !row.local.interrupted {
          ScanViewer(capture: row.local, source: source, placeViewer: controls)
        } else if let feed, let version = visit.version {
          HistoricalMesh(feed: feed, version: version, controls: controls)
        } else {
          let status = row?.placeStatus ?? PlaceStatus("Cloud")
          Text(status.title(date: Date(timeIntervalSince1970: visit.start)))
            .font(.instrument(.body)).foregroundStyle(HexStyle.mute)
            .onAppear { controls.loading = false }
        }
      }
    }
    .task {
      do { try await Task.sleep(for: .milliseconds(80)) } catch { return }
      started = true
    }
    .onChange(of: controls.loading) { _, loading in if !loading { ready(controls) } }
  }
}
