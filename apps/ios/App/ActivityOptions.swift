import Foundation
import SwiftUI

@MainActor struct ActivityOptions: View {
  let data: ActivityData
  let clock: ActivityPlayback
  let feed: PlaceFeed?
  @Binding var rules: PlaceAlerts?
  let close: () -> Void
  @State private var draft = ""
  @State private var editing: UUID?
  @State private var removing: UUID?
  @State private var busy = false
  @State private var failed = false

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 4) {
        HStack {
          Text("Activity").placeTitle()
          Spacer()
          Button(action: close) { RoundIcon(symbol: "xmark") }
            .accessibilityLabel("Close").accessibilityIdentifier("activity.close")
        }
        if let rules, rules.available || !rules.alerts.isEmpty {
          alerts(rules).disabled(busy)
        }
        if !data.lanes.isEmpty {
          Text("Rows").font(.instrument(.label, strong: true)).padding(.top, 12)
          ForEach(clock.rows(data)) { lane in
            row(lane)
          }
        }
      }.padding(16).buttonStyle(.plain).font(.instrument(.body))
    }
    .confirmationDialog("Delete alert?", isPresented: Binding(
      get: { removing != nil }, set: { if !$0 { removing = nil } })
    ) {
      if let removing {
        Button("Delete", role: .destructive) { submit(.remove(removing)) }
      }
    }
  }

  private func row(_ lane: ActivityData.Lane) -> some View {
    let visible = !clock.hidden.contains(lane.id)
    let rows = clock.rows(data)
    return HStack(spacing: 0) {
      Button {
        clock.toggleRow(lane.id)
      } label: {
        Label(lane.name, systemImage: visible ? "checkmark.circle.fill" : "circle")
          .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
      }.accessibilityValue(visible ? "Shown" : "Hidden")
      if lane.id != rows.first?.id {
        Button { clock.move(lane.id, by: -1, in: data) } label: {
          Image(systemName: "chevron.up").frame(width: 44, height: 44)
        }.accessibilityLabel("Move \(lane.name) up")
      }
      if lane.id != rows.last?.id {
        Button { clock.move(lane.id, by: 1, in: data) } label: {
          Image(systemName: "chevron.down").frame(width: 44, height: 44)
        }.accessibilityLabel("Move \(lane.name) down")
      }
    }
  }

  private func alerts(_ state: PlaceAlerts) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      if let until = state.pausedUntil, until > Date() {
        Text("Paused · " + until.formatted(date: .abbreviated, time: .shortened))
      }
      if state.available || editing != nil {
        HStack {
          TextField("Tell me when…", text: $draft).frame(minHeight: 44)
            .accessibilityIdentifier("activity.alert")
          if !draft.isEmpty || editing != nil {
            Button("Cancel") { editing = nil; draft = "" }.frame(minHeight: 44)
          }
          if (2...120).contains(draft.trimmingCharacters(in: .whitespacesAndNewlines).count) {
            Button("Save") { submit(.save(draft, editing)) }.frame(minWidth: 44, minHeight: 44)
          }
        }
      }
      ForEach(state.alerts) { rule in
        HStack {
          Button(rule.text) { draft = rule.text; editing = rule.id }.frame(minHeight: 44)
          Spacer()
          Button { submit(.notify(rule.id, !rule.notify)) } label: {
            Image(systemName: rule.notify ? "bell" : "bell.slash").frame(width: 44, height: 44)
          }.accessibilityLabel(rule.notify ? "Mute alert" : "Unmute alert")
          Button { removing = rule.id } label: {
            Image(systemName: "trash").frame(width: 44, height: 44)
          }.accessibilityLabel("Delete alert")
        }
      }
      if failed { Text("Unavailable").foregroundStyle(HexStyle.mute) }
    }
  }

  private func submit(_ change: PlaceFeed.AlertChange) {
    guard !busy, let feed else { return }
    busy = true
    failed = false
    Task {
      defer { busy = false }
      do {
        try await feed.change(change)
        draft = ""
        editing = nil
        rules = try await feed.alerts()
      } catch { failed = true }
    }
  }
}
