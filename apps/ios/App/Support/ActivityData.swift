import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

struct CameraActivity: Decodable, Sendable {
  struct Span: Decodable, Sendable { let start, end: Date }
  struct Sensor: Decodable, Sendable { let id: UUID; let spans: [Span] }
  let sensors: [Sensor]
}

struct PlaceAlerts: Decodable, Sendable {
  struct Rule: Decodable, Sendable, Identifiable {
    let id: UUID
    let text: String
    let notify: Bool
  }
  let available: Bool
  var pausedUntil: Date?
  let alerts: [Rule]
}

extension PlaceSnapshot {
  struct Scan: Decodable, Sendable {
    let id: UUID
    var captureId, sensorId: UUID?
    let startedAt: Date
    var stoppedAt: Date?
    /// How it was lined up with the place: "locked", "approximate" (GPS only)...
    var placement, result: String?
    var sceneGroup: UUID?
  }
  struct Event: Decodable, Sendable {
    struct Payload: Decodable, Sendable {
      var label, alertId: String?
      var evidenceRefs: [String]?
      enum CodingKeys: String, CodingKey { case label, alertId, evidenceRefs }
      init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        label = try? values.decode(String.self, forKey: .label)
        alertId = try? values.decode(String.self, forKey: .alertId)
        evidenceRefs = try? values.decode([String].self, forKey: .evidenceRefs)
      }
    }
    let id: UUID
    let time: Date
    let kind: String
    var sensorId: UUID?
    let payload: Payload
  }
}

extension PlaceFeed {
  func activity(_ scale: ActivityScale, using transport: any APITransport = URLSessionAPITransport())
    async throws -> CameraActivity {
    let query = [URLQueryItem(name: "from", value: Date(timeIntervalSince1970: scale.lower).ISO8601Format()),
      URLQueryItem(name: "to", value: Date(timeIntervalSince1970: scale.upper).ISO8601Format())]
    let url = base.appendingPathComponent("activity").appending(queryItems: query)
    return try Self.decode(CameraActivity.self, await read(url, using: transport))
  }

  func alerts(using transport: any APITransport = URLSessionAPITransport()) async throws -> PlaceAlerts {
    try Self.decode(PlaceAlerts.self, await read(base.appendingPathComponent("alerts"), using: transport))
  }

  enum AlertChange: Sendable {
    case save(String, UUID?), notify(UUID, Bool), remove(UUID)
  }
  func change(_ change: AlertChange, using transport: any APITransport = URLSessionAPITransport()) async throws {
    var request = PhoneReads.request(base.appendingPathComponent("alerts"), configuration: configuration)
    let id: UUID?
    switch change {
    case .save(let text, let existing):
      let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
      guard (2...120).contains(value.count) else { throw APIError.invalidResponse }
      id = existing
      request.httpMethod = existing == nil ? "POST" : "PATCH"
      request.httpBody = try JSONEncoder().encode(["text": value])
    case .notify(let existing, let notify):
      id = existing
      request.httpMethod = "PATCH"
      request.httpBody = try JSONEncoder().encode(["notify": notify])
    case .remove(let existing):
      id = existing
      request.httpMethod = "DELETE"
    }
    if let id { request.url = base.appendingPathComponent("alerts/\(id.uuidString)") }
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    let (_, response) = try await transport.data(for: request)
    guard (200..<300).contains(response.statusCode) else { throw APIError.httpStatus(response.statusCode) }
  }
}

struct ActivityData: Sendable {
  enum Row: Hashable, Sendable {
    case scans, camera(UUID), people, changes, alerts
  }
  struct Lane: Identifiable, Sendable {
    let id: Row
    let name: String
    var spans: [ClosedRange<Double>] = []
  }
  struct Visit: Identifiable, Sendable, Equatable {
    let id: String
    let start, end: Double
    var local: String?
    var scan: UUID?
    var version: Int?
    var key: String { id + "/" + (version.map { String($0) } ?? "") }
  }
  struct Mark: Sendable {
    let time: Double
    let row: Row
    let camera: UUID?
    let text: String
  }

  let visits: [Visit]
  let lanes: [Lane]
  let events: [Mark]
  let simulated: Bool

  var hasActivity: Bool { !lanes.isEmpty }

  init(place: ScanPlace, snapshot: PlaceSnapshot? = nil, activity: CameraActivity? = nil,
    now: Date = Date(), fixture: Bool = false) {
    var scans = [Visit]()
    var scanIDs = [UUID: Int](), captureIDs = [UUID: Int]()
    for entry in place.timeline {
      let index = scans.count
      var duration: Double = 0
      var local: String?
      var serverID: UUID?
      switch entry {
      case .local(let row):
        local = row.id
        duration = max(0, row.details?.duration ?? 0)
        if let id = UUID(uuidString: row.local.id) { scanIDs[id] = index }
        if let id = row.local.upload?.bundleID { scanIDs[id] = index }
        if let id = row.local.upload?.captureID.flatMap(UUID.init(uuidString:)) { captureIDs[id] = index }
      case .server(let record):
        serverID = record.scanId
        if let id = record.scanId { scanIDs[id] = index }
        if let id = record.captureId { captureIDs[id] = index }
      }
      // Synthetic folders have the runner's creation date, even with a frozen UI clock.
      let t = (fixture && local != nil ? min(now, entry.date) : entry.date).timeIntervalSince1970
      scans.append(Visit(id: entry.id, start: t, end: t + duration, local: local, scan: serverID))
    }
    for scan in snapshot?.scans ?? [] {
      let index = scanIDs[scan.id] ?? scan.captureId.flatMap { captureIDs[$0] }
      let prior = index.map { scans[$0] }
      let t = scan.startedAt.timeIntervalSince1970
      let end = scan.stoppedAt?.timeIntervalSince1970 ?? prior.map { t + $0.end - $0.start } ?? t
      let visit = Visit(id: prior?.id ?? scan.id.uuidString, start: t, end: max(t, end),
        local: prior?.local, scan: scan.id)
      if let index { scans[index] = visit } else { scans.append(visit) }
    }
    visits = scans.filter { $0.start > Date.distantPast.timeIntervalSince1970 && $0.start <= now.timeIntervalSince1970 }
      .sorted { $0.start == $1.start ? $0.id < $1.id : $0.start < $1.start }
    var rows = [Lane]()
    if !visits.isEmpty { rows.append(Lane(id: .scans, name: "Scans", spans: visits.map { $0.start...$0.end })) }
    let cameras = (snapshot?.sensors ?? []).filter(\.camera)
    simulated = snapshot?.scene.simulated == true || cameras.contains { $0.simulated == true }
    var owners = [UUID: UUID]()
    for camera in cameras { for alias in camera.identities { owners[alias] = camera.id } }
    var seen = Set<UUID>()
    var marks = [Mark]()
    for event in snapshot?.events ?? [] where event.kind != "relocalized" && event.time <= now {
      guard seen.insert(event.id).inserted else { continue }
      let row: Row
      var word = event.kind
      switch event.kind {
      case "alert":
        guard event.payload.alertId != nil else { continue }
        row = .alerts
        word = ""
      case "entered", "left", "lost", "occluded":
        row = .people
        if word == "lost" { word = "left" }
      default:
        row = .changes
        if word == "departed" { word = "removed" }
        if word == "arrived" { word = "added" }
      }
      let ref = event.payload.evidenceRefs?.first?.split(separator: ":").first
      let camera = (event.sensorId ?? ref.flatMap { UUID(uuidString: String($0)) }).flatMap { owners[$0] }
      let text = [event.payload.label ?? "", word].filter { !$0.isEmpty }.joined(separator: " ")
      marks.append(Mark(time: event.time.timeIntervalSince1970, row: row, camera: camera,
        text: text.prefix(1).uppercased() + text.dropFirst()))
    }
    events = marks.sorted { $0.time < $1.time }
    for camera in cameras {
      var spans = [ClosedRange<Double>]()
      for record in activity?.sensors ?? [] where owners[record.id] == camera.id {
        for span in record.spans where span.end >= span.start {
          spans.append(span.start.timeIntervalSince1970...span.end.timeIntervalSince1970)
        }
      }
      if !spans.isEmpty || marks.contains(where: { $0.camera == camera.id }) {
        rows.append(Lane(id: .camera(camera.id), name: camera.name, spans: spans))
      }
    }
    for (row, title) in [(Row.people, "People"), (.changes, "Changes"), (.alerts, "Alerts")] {
      if marks.contains(where: { $0.row == row }) { rows.append(Lane(id: row, name: title)) }
    }
    lanes = rows
  }

  func end(now: Date, live: Bool) -> Date {
    guard !live, events.isEmpty, lanes.allSatisfy({ $0.id == .scans }),
      let visit = visits.last else { return now }
    return min(now, Date(timeIntervalSince1970: visit.end))
  }

  func visit(at time: Double) -> Visit? {
    var low = 0, high = visits.count
    while low < high {
      let mid = (low + high) / 2
      if visits[mid].start <= time { low = mid + 1 } else { high = mid }
    }
    return low > 0 ? visits[low - 1] : nil
  }
}
