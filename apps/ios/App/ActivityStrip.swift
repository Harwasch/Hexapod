import Foundation
import SwiftUI

@MainActor struct ActivityStrip: View {
  let data: ActivityData
  let clock: ActivityPlayback
  let expanded, live, dated: Bool
  let open, close, more: () -> Void
  var chartLimit: CGFloat = 222

  private var rows: [ActivityData.Lane] { clock.visibleRows(data) }
  private var marks: [ActivityData.Mark] { data.events.filter { !clock.hidden.contains($0.row) } }
  private var starts: [Double] {
    marks.map(\.time) + (clock.hidden.contains(.scans) ? [] : data.visits.map(\.start))
  }
  private var cursor: Double { clock.cursor ?? clock.scale.upper }
  private var date: Date { Date(timeIntervalSince1970: cursor) }
  private var rowHeight: CGFloat { 24 }
  private var labelWidth: CGFloat { 68 }
  private var activity: Bool { !data.events.isEmpty }
  private var chartHeight: CGFloat { 29 + rowHeight * CGFloat(max(1, rows.count + (activity ? 1 : 0))) }

  var body: some View {
    Group {
      if expanded {
        VStack(spacing: 0) {
          PanelGrip(close: close)
          readout
          if chartHeight > chartLimit {
            ScrollView { chart }.frame(height: chartLimit)
          } else { chart }
          overview
          transport
        }.padding(.horizontal, 14).padding(.bottom, 8)
          .background(HexStyle.up.opacity(0.97))
          .overlay(alignment: .top) { HexStyle.line.frame(height: 1) }
      } else {
        Button(action: open) {
          VStack(spacing: 1) {
            HStack {
              Text(Date(timeIntervalSince1970: clock.scale.first).formatted(.dateTime.month(.abbreviated).day()))
              Spacer()
              if clock.cursor != nil { Text(stamp) }
              Spacer()
              Text(Date(timeIntervalSince1970: clock.scale.last).formatted(.dateTime.month(.abbreviated).day()))
            }.font(.counter(.caption)).foregroundStyle(HexStyle.mute)
            plot(compact: true).frame(height: 24)
          }.frame(minHeight: 44).contentShape(Rectangle())
        }.padding(.horizontal, 16).accessibilityLabel("Activity").accessibilityIdentifier("place.activity")
      }
    }
    .task(id: expanded && clock.playing) {
      guard expanded && clock.playing else { return }
      let start = Date()
      var elapsed = 0.0
      while !Task.isCancelled && clock.playing {
        do { try await Task.sleep(for: .milliseconds(100)) } catch { return }
        let next = Date().timeIntervalSince(start).rounded(.down)
        if next > elapsed { clock.advance(next - elapsed); elapsed = next }
      }
    }
    .onDisappear { clock.pause(); clock.endInteraction() }
  }

  private var stamp: String {
    date.formatted(.dateTime.month(.abbreviated).day()) + "  " +
      date.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute().second())
  }

  private var readout: some View {
    HStack {
      Text(stamp).font(.instrument(.label, strong: true)).monospacedDigit()
        .accessibilityIdentifier(dated ? "activity.past" : "activity.time")
      Spacer(minLength: 4)
      if cursor < clock.scale.first || cursor > clock.scale.last {
        Button { clock.reveal() } label: {
          Image(systemName: cursor < clock.scale.first ? "arrow.left" : "arrow.right")
            .frame(width: 44, height: 44)
        }.accessibilityLabel("Show selected time")
      } else if let event = marks.last(where: { abs($0.time - cursor) < 0.5 }) {
        Text(event.text).lineLimit(1).font(.instrument(.caption)).foregroundStyle(HexStyle.mute)
      }
    }.frame(minHeight: 32)
  }

  private var chart: some View {
    HStack(alignment: .top, spacing: 0) {
      VStack(alignment: .leading, spacing: 0) {
        if activity { Text("Activity").frame(height: rowHeight) }
        ForEach(rows) { row in
          Text(row.name).lineLimit(1).frame(height: rowHeight)
        }
      }.font(.instrument(.caption)).foregroundStyle(HexStyle.mute)
        .padding(.top, 29).frame(width: labelWidth, alignment: .leading)
      GeometryReader { geometry in
        let width = Double(geometry.size.width)
        plot(compact: false).contentShape(Rectangle())
          .gesture(DragGesture(minimumDistance: 0)
            .onChanged { value in
              clock.drag(start: Double(value.startLocation.x), y: Double(value.startLocation.y),
                x: Double(value.location.x), width: width, starts: starts, activity: activity)
            }.onEnded { value in
              clock.finishDrag(start: Double(value.startLocation.x), x: Double(value.location.x),
                width: width, starts: starts)
            })
          .simultaneousGesture(MagnifyGesture().onChanged { value in
            clock.magnify(Double(value.magnification), anchor: Double(value.startAnchor.x))
          }.onEnded { _ in clock.endInteraction() })
          .simultaneousGesture(TapGesture(count: 2).onEnded { clock.fit() })
          .accessibilityElement(children: .ignore).accessibilityLabel("Time line")
          .accessibilityIdentifier("activity.ruler").accessibilityValue(stamp)
          .accessibilityAdjustableAction { direction in
            clock.pause()
            switch direction {
            case .increment: clock.seek(starts.filter { $0 > cursor }.min() ?? clock.scale.upper)
            case .decrement: clock.seek(starts.filter { $0 < cursor }.max() ?? clock.scale.lower)
            @unknown default: break
            }
          }
      }
    }.frame(height: chartHeight)
  }

  private func plot(compact: Bool) -> some View {
    let scale = clock.scale
    let lanes = rows
    let visible = marks
    let cursor = self.cursor
    let selection = clock.selection
    let showActivity = activity
    let current = live && clock.cursor == nil
    return Canvas { context, size in
      let width = Double(size.width), height = Double(size.height)
      guard width > 0 else { return }
      func bar(_ x: Double, _ y: Double, _ w: Double, _ h: Double, _ color: Color) {
        context.fill(Path(CGRect(x: x, y: y, width: w, height: h)), with: .color(color))
      }
      func x(_ time: Double) -> Double { scale.position(time) * width }
      let top = compact ? 0.0 : 29.0
      if !compact {
        var right = -1.0
        for tick in scale.ticks(width: width) {
          let pos = x(tick.id)
          bar(pos, 23, 1, 6, HexStyle.mute)
          bar(pos, 29, 1, height - 29, HexStyle.line.opacity(0.55))
          let text = Text(tick.label).font(.counter(.caption)).foregroundColor(HexStyle.mute)
          let label = context.resolve(text)
          let length = Double(label.measure(in: size).width)
          let left = max(0, min(width - length, pos - length / 2))
          if left > right {
            context.draw(label, at: CGPoint(x: left, y: 10), anchor: .leading)
            right = left + length + 3
          }
        }
      }
      if showActivity {
        let bins = scale.histogram(visible.map(\.time), width: width)
        let peak = Double(max(2, bins.max() ?? 0))
        for (index, count) in bins.enumerated() where count > 0 {
          let h = 20 * Double(count) / peak
          bar(Double(index) * width / Double(bins.count), top + 22 - h, 2, h, HexStyle.mute)
        }
      }
      for (index, lane) in lanes.enumerated() {
        let base = compact ? 0 : top + Double(index + (showActivity ? 1 : 0)) * 24
        if !compact { bar(0, base, width, 1, HexStyle.line.opacity(0.7)) }
        if compact && lane.id != .scans && !visible.isEmpty { continue }
        for span in lane.spans where span.upperBound >= scale.first && span.lowerBound <= scale.last {
          if lane.id == .scans {
            if let mark = scale.scanBar(span, width: width, compact: compact) {
              bar(mark.lowerBound, base + 6, mark.upperBound - mark.lowerBound, 10, HexStyle.ink)
            }
          } else {
            let left = min(width - 2, max(0, x(span.lowerBound)))
            bar(left, base + 11, max(2, min(width, x(span.upperBound)) - left), 2, HexStyle.mute)
          }
        }
        if !compact {
          for mark in visible where mark.time >= scale.first && mark.time <= scale.last {
            if mark.row == lane.id || mark.camera.map({ ActivityData.Row.camera($0) == lane.id }) == true {
              bar(min(width - 3, x(mark.time)), base + 8, 3, 8, HexStyle.mute)
            }
          }
        }
      }
      bar(0, height - 1, width, 1, HexStyle.line)
      if let selection {
        bar(selection.lowerBound * width, top, (selection.upperBound - selection.lowerBound) * width,
          height - top, HexStyle.ink.opacity(0.14))
      }
      if cursor >= scale.first && cursor <= scale.last {
        let pos = min(width - 1, x(cursor))
        let ink = current ? HexStyle.live : HexStyle.ink
        bar(pos, 15 - (compact ? 15 : 0), 1, height, ink)
        bar(pos - 6, compact ? 0 : 15, 7, 1, ink)
      }
    }
  }

  private var overview: some View {
    GeometryReader { geo in
      let scale = clock.scale
      let width = geo.size.width
      let starts = self.starts
      ZStack(alignment: .leading) {
        HexStyle.line.frame(height: 4)
        Canvas { context, size in
          var year = scale
          year.fit()
          let bins = year.histogram(starts, width: Double(size.width))
          for (index, count) in bins.enumerated() where count > 0 {
            let pos = size.width * CGFloat(index) / CGFloat(bins.count)
            context.fill(Path(CGRect(x: pos, y: 0, width: 2, height: 4)), with: .color(HexStyle.mute))
          }
        }.frame(height: 4)
        HexStyle.ink.frame(width: max(3, width * CGFloat(scale.span / scale.total)), height: 4)
          .offset(x: width * CGFloat((scale.first - scale.lower) / scale.total))
      }.frame(height: 44).contentShape(Rectangle())
        .gesture(DragGesture(minimumDistance: 0).onChanged { value in
          clock.overview(at: Double(value.location.x / max(1, width)))
        })
        .accessibilityElement(children: .ignore).accessibilityLabel("Visible range")
    }.frame(height: 44).padding(.leading, labelWidth)
  }

  private var transport: some View {
    HStack {
      Button { clock.live(now: data.end(now: LaunchMode.current.date(), live: live)) } label: {
        HStack(spacing: 6) {
          if live { Circle().fill(HexStyle.live).frame(width: 8, height: 8) }
          Text(live ? "Live" : "Latest").font(.instrument(.body))
        }.frame(minWidth: 44, minHeight: 44)
      }.accessibilityIdentifier("activity.live")
      Spacer()
      Button(action: more) { Image(systemName: "ellipsis").frame(width: 44, height: 44) }
        .accessibilityLabel("More time controls").accessibilityIdentifier("activity.more")
    }.overlay {
      Button { clock.toggle(starts: starts) } label: {
        Image(systemName: clock.playing ? "pause.fill" : "play.fill").frame(width: 44, height: 44)
      }.accessibilityLabel(clock.playing ? "Pause" : "Play").accessibilityIdentifier("activity.play")
    }
  }
}
