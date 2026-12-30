import Foundation
import Observation

/// Cursor changes never write the library selection. Live returns to the
/// original viewer and its orbit. Panning alone leaves the cursor in place.
@MainActor @Observable final class ActivityPlayback {
  private(set) var scale: ActivityScale
  private(set) var cursor: Double?
  private(set) var playing = false
  var hidden = Set<ActivityData.Row>()
  var order: [ActivityData.Row] = []
  var selection: ClosedRange<Double>?
  private var dragStart: ActivityScale?
  private var dragMode: ActivityScale.Drag?
  private var pinchStart: ActivityScale?

  init(now: Date = Date()) { scale = ActivityScale(now: now) }

  func rows(_ data: ActivityData) -> [ActivityData.Lane] {
    let arranged = order.compactMap { key in data.lanes.first { $0.id == key } }
    return arranged + data.lanes.filter { !order.contains($0.id) }
  }

  func visibleRows(_ data: ActivityData) -> [ActivityData.Lane] {
    rows(data).filter { !hidden.contains($0.id) }
  }

  func toggleRow(_ row: ActivityData.Row) {
    if !hidden.insert(row).inserted { hidden.remove(row) }
  }

  func reveal() { scale.reveal(cursor ?? scale.upper) }

  func move(_ row: ActivityData.Row, by step: Int, in data: ActivityData) {
    var keys = rows(data).map(\.id)
    guard let index = keys.firstIndex(of: row), keys.indices.contains(index + step) else { return }
    keys.swapAt(index, index + step)
    order = keys
  }

  func live(now: Date = Date()) {
    playing = false
    cursor = nil
    scale = ActivityScale(now: now)
    endInteraction()
  }
  func refresh(now: Date) {
    if scale.upper != now.timeIntervalSince1970 && cursor == nil && dragStart == nil && pinchStart == nil && scale.last == scale.upper {
      var next = ActivityScale(now: now)
      next.set(start: next.upper - scale.span, duration: scale.span)
      scale = next
    }
  }
  func fit() { pause(); endInteraction(); scale.fit() }
  func pause() { playing = false }
  func toggle(starts: [Double]) {
    if playing { pause(); return }
    if cursor == nil { seek(starts.filter { $0 >= scale.lower && $0 < scale.upper }.max() ?? scale.lower) }
    playing = true
  }
  func advance(_ seconds: Double) {
    guard playing, let cursor else { return }
    seek(cursor + seconds)
  }
  func seek(_ value: Double) {
    guard value.isFinite else { return }
    if value >= scale.upper {
      cursor = nil
      pause()
    } else { cursor = max(scale.lower, value) }
    scale.reveal(cursor ?? scale.upper)
  }
  func overview(at fraction: Double) {
    pause()
    scale.set(start: scale.lower + fraction * scale.total - scale.span / 2, duration: scale.span)
  }
  func magnify(_ factor: Double, anchor: Double) {
    pause()
    dragStart = nil
    selection = nil
    if pinchStart == nil { pinchStart = scale }
    guard var next = pinchStart else { return }
    next.zoom(factor, at: anchor)
    scale = next
  }
  func drag(start: Double, y: Double, x: Double, width: Double, starts: [Double], activity: Bool) {
    guard width > 0, pinchStart == nil else { return }
    pause()
    if dragStart == nil {
      dragStart = scale
      dragMode = scale.drag(x: start, y: y, width: width, cursor: cursor ?? scale.upper, hasActivity: activity)
    }
    guard var initial = dragStart else { return }
    switch dragMode {
    case .range:
      selection = max(0, min(1, min(start, x) / width))...max(0, min(1, max(start, x) / width))
      seek(initial.hit(x, width: width, starts: starts))
    case .pan where abs(x - start) > 3:
      initial.pan((x - start) / width)
      scale = initial
    case .seek: seek(initial.hit(x, width: width, starts: starts))
    default: break
    }
  }
  func finishDrag(start: Double, x: Double, width: Double, starts: [Double]) {
    guard let initial = dragStart, width > 0 else { return }
    if let selection, abs(x - start) > 6 {
      scale = initial
      scale.select(from: selection.lowerBound, to: selection.upperBound)
      seek(scale.time(0.5))
    } else if abs(x - start) <= 3 { seek(initial.hit(x, width: width, starts: starts)) }
    endInteraction()
  }
  func endInteraction() {
    selection = nil
    pinchStart = nil
    dragStart = nil
    dragMode = nil
  }
}
