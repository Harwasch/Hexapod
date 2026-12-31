import Foundation
import Upload

/// The release folder is authoritative until the first verified organization profile.
/// A durable intent precedes every rename. Opening any inventory finishes that intent
/// with its original destination, even if a different person is now signed in.
struct RecordingHomes: Sendable {
  let support: URL
  private static let lock = NSLock()
  private var fm: FileManager { .default }
  private var accounts: URL { support.appendingPathComponent("Accounts") }
  private var layout: URL { accounts.appendingPathComponent("layout.json") }
  private var journal: URL { accounts.appendingPathComponent("move.json") }

  private struct Layout: Codable {
    let principal: String?
    let home: String
    var imported: String?
  }
  private struct Move: Codable {
    let sources: [String]
    let destination: String
    let layout: Layout?
    var ids: [String]?
    var replacements: [String: UUID]?
  }

  private func base(_ scope: String) throws -> URL {
    if scope.isEmpty { return support }
    let parts = scope.components(separatedBy: "/")
    guard scope == "Guest" || (scope.count == 64 && scope.allSatisfy(\.isHexDigit)) ||
      (parts.count == 2 && parts.allSatisfy { UUID(uuidString: $0) != nil })
    else { throw AccountError.unavailable }
    return accounts.appendingPathComponent(scope)
  }

  func root(for session: AccountSession?) throws -> URL {
    try Self.lock.withLock {
      try recover()
      let scope: String
      if let session, session.profile != nil {
        scope = session.scope
      } else if fm.fileExists(atPath: layout.path) {
        let installed = try JSONDecoder().decode(Layout.self, from: Data(contentsOf: layout))
        if let session, installed.principal == session.scope || installed.imported == session.scope {
          scope = installed.home
        }
        else { scope = session?.scope ?? "Guest" }
      } else { scope = "" }
      return try base(scope).appendingPathComponent("Captures")
    }
  }

  /// A pending session can outlive a restart. File the release tree before its
  /// owner's saved session can be replaced, even before a new profile is available.
  func fileReleased(previous: AccountSession?, checkpoint: () throws -> Void = {}) throws {
    try Self.lock.withLock {
      try recover()
      guard !fm.fileExists(atPath: layout.path) else { return }
      let previous = previous?.guestAtSignIn == true ? nil : previous
      let destination = previous?.profile.map { $0.id.uuidString + "/" + $0.homeOrganizationId.uuidString }
        ?? previous?.legacyScope ?? "Guest"
      let installed = Layout(principal: previous?.legacyScope, home: destination)
      try begin(Move(sources: [""], destination: destination, layout: installed), checkpoint)
    }
  }

  func activate(previous: AccountSession?, current: AccountSession, imported: String? = nil,
    checkpoint: () throws -> Void = {}) throws {
    guard let profile = current.profile else { return }
    let same = previous?.principal != nil && previous?.principal == current.principal &&
      previous?.guestAtSignIn != true
    if let existing = previous?.profile, same || previous?.legacyScope == imported,
      existing.id != profile.id { throw AccountError.unavailable }
    if !same { try fileReleased(previous: previous, checkpoint: checkpoint) }
    try Self.lock.withLock {
      try recover()
      let home = profile.id.uuidString + "/" + profile.homeOrganizationId.uuidString
      let former = current.legacyScope
      let initial = !fm.fileExists(atPath: layout.path)
      var sources = initial ? ["", former] : [former]
      if let imported { sources.append(imported) }
      let installed = Layout(principal: former, home: home, imported: imported)
      if try sources.contains(where: { fm.fileExists(atPath: try base($0).path) }) || initial {
        try begin(Move(sources: sources, destination: home, layout: installed), checkpoint)
      }
    }
  }

  private func begin(_ move: Move, _ checkpoint: () throws -> Void) throws {
    try fm.createDirectory(at: accounts, withIntermediateDirectories: true)
    try JSONEncoder().encode(move).write(to: journal, options: .atomic)
    try checkpoint()
    try recover(checkpoint)
  }

  private func recover(_ checkpoint: () throws -> Void = {}) throws {
    guard fm.fileExists(atPath: journal.path) else { return }
    let move = try JSONDecoder().decode(Move.self, from: Data(contentsOf: journal))
    try CaptureInventory.relocating { try finish(move, checkpoint) }
  }

  private func finish(_ move: Move, _ checkpoint: () throws -> Void) throws {
    let target = try base(move.destination)
    for scope in move.sources {
      let source = try base(scope)
      guard source != target else { throw AccountError.unavailable }
      // Companions first. The recording is the last rename and never gets copied.
      for name in ["Uploads", "ScanData", "ScanRecovery", "PhoneResults", "PlaceMaps",
        "Quarantine", "DiscardedScans", "PhoneHistory.json", "Captures"] {
        if let ids = move.ids {
          guard name != "PhoneHistory.json" else { continue }
          for id in ids {
            guard !id.isEmpty, !id.contains("/"), id != ".", id != ".." else { throw AccountError.unavailable }
            let paths = name == "Quarantine" ? ["Quarantine/Uploads", "Quarantine/ScanData", "Quarantine/Captures"] : [name]
            for path in paths {
              let original = source.appendingPathComponent(path + "/" + id)
              let replacement = move.replacements?[id]?.uuidString
              let destination = target.appendingPathComponent(path + "/" + (replacement ?? id))
              if replacement != nil, name == "Uploads" {
                // Retain staged bytes without inheriting multipart receipts, retries or processing choices.
                try relocate(original, destination.appendingPathComponent("Previous"), checkpoint)
              } else {
                if replacement != nil, name == "Captures", fm.fileExists(atPath: original.path) {
                  try rebindModel(from: id, to: destination, checkpoint)
                  try detachGuestLinks(at: destination, checkpoint)
                }
                try relocate(original, destination, checkpoint)
              }
            }
          }
        } else {
          try relocate(source.appendingPathComponent(name), target.appendingPathComponent(name), checkpoint)
        }
      }
    }
    if let state = move.layout {
      try JSONEncoder().encode(state).write(to: layout, options: .atomic)
      try checkpoint()
    }
    try fm.removeItem(at: journal)
    try checkpoint()
  }

  /// Model jobs are local and identify their capture by directory name.
  /// A replay after the atomic replacement sees the new id and leaves the job alone.
  private func rebindModel(from id: String, to directory: URL, _ checkpoint: () throws -> Void) throws {
    let file = ScanSidecars(capture: directory).job
    guard fm.fileExists(atPath: file.path) else { return }
    let data = try ScanMetadata.read(file, limit: 1 << 20)
    guard var job = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
      job["id"] as? String == id else { return }
    job["id"] = directory.lastPathComponent
    if job["startedAt"] as? String == id { job["startedAt"] = directory.lastPathComponent }
    try JSONSerialization.data(withJSONObject: job).write(to: file, options: .atomic)
    try checkpoint()
  }

  /// Keep the immutable capture intact. A later account visit can write its own place.
  private func detachGuestLinks(at directory: URL, _ checkpoint: () throws -> Void) throws {
    let row = LocalCapture(directory: directory, upload: nil)
    let retired = ScanSidecars(capture: directory).guestLinks
    try fm.createDirectory(at: retired, withIntermediateDirectories: true)
    try checkpoint()
    try relocate(retired.deletingLastPathComponent().appendingPathComponent("place.json"),
      retired.appendingPathComponent("place.json"), checkpoint)
    try relocate(PhoneSplatRecord.directory(for: row).appendingPathComponent("cloud.json"),
      retired.appendingPathComponent("cloud.json"), checkpoint)
  }

  private func relocate(_ source: URL, _ target: URL, _ checkpoint: () throws -> Void) throws {
    guard fm.fileExists(atPath: source.path) else { return }
    if fm.fileExists(atPath: target.path) {
      // Existing caches may be newer. Never replace an existing recording or its journal.
      if source.lastPathComponent == "PhoneHistory.json" { return }
      guard try source.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]).isDirectory == true,
        try source.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true,
        try target.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true else {
        throw AccountError.unavailable
      }
      for name in try fm.contentsOfDirectory(atPath: source.path) {
        try relocate(source.appendingPathComponent(name), target.appendingPathComponent(name), checkpoint)
      }
      return
    }
    try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
    try fm.moveItem(at: source, to: target)
    try checkpoint()
  }
}

extension RecordingHomes {
  struct GuestList: Sendable {
    let presentation = UUID()
    let recordings: [LocalCapture]
    let ask: Bool
    let available: [String]
    let restart: Set<String>
    var ids: [String] { recordings.map(\.id).sorted() }
  }

  private var kept: URL { accounts.appendingPathComponent("kept.json") }

  private func guests() throws -> GuestList {
    let root = try base("Guest").appendingPathComponent("Captures")
    let rows = try CaptureInventory.list(at: root, forPlaces: true)
    let retained = (try? JSONDecoder().decode([String].self, from: Data(contentsOf: kept))) ?? []
    let grouped = Dictionary(grouping: rows, by: \.id)
    var restart = Set<String>()
    let available = rows.filter { row in
      guard grouped[row.id]?.count == 1, row.belongs(to: root),
        !fm.fileExists(atPath: row.directory.appendingPathComponent(StoredScan.file).path) else { return false }
      let uploads = row.uploadDirectory
      let state = uploads.appendingPathComponent("upload.json")
      if fm.fileExists(atPath: state.path) {
        guard let upload = try? UploadState.load(from: state), !upload.uploadComplete else { return false }
        restart.insert(row.id)
      }
      if fm.fileExists(atPath: uploads.path) {
        guard let names = try? fm.contentsOfDirectory(atPath: uploads.path) else { return false }
        if names.contains(FullArchive.marker) || names.contains(where: { $0.hasPrefix("upload.rejected-") }) {
          restart.insert(row.id)
        }
      }
      let info = row.directory.appendingPathComponent("capture-info.json")
      if fm.fileExists(atPath: info.path) {
        guard let data = try? ScanMetadata.read(info, limit: 64 << 10),
          let details = CaptureDetails.read(data) else { return false }
        if details.siteID != nil { restart.insert(row.id) }
      }
      // A live or lost registration can exist before the first upload.json write.
      if UUID(uuidString: row.id) != nil || ScanVisit.read(row.directory)?.sceneID != nil {
        restart.insert(row.id)
      }
      return true
    }.map(\.id).sorted()
    return GuestList(recordings: rows, ask: available.contains { !retained.contains($0) }, available: available, restart: restart)
  }

  func guestList() throws -> GuestList {
    try Self.lock.withLock {
      try recover()
      return try guests()
    }
  }

  func decide(_ shown: GuestList, add: Bool, session: AccountSession,
    checkpoint: () throws -> Void = {}) throws {
    try Self.lock.withLock {
      try recover()
      let live = try guests()
      guard let profile = session.profile, !session.usableToken.isEmpty,
        !shown.ids.isEmpty, live.ids == shown.ids, live.available == shown.available,
        live.restart == shown.restart else { throw AccountError.unavailable }
      guard add else {
        try JSONEncoder().encode(shown.ids).write(to: kept, options: .atomic)
        return
      }
      let home = profile.id.uuidString + "/" + profile.homeOrganizationId.uuidString
      guard !shown.available.isEmpty else { throw AccountError.unavailable }
      let replacements = Dictionary(uniqueKeysWithValues: shown.restart.map { ($0, UUID()) })
      try begin(Move(sources: ["Guest"], destination: home, layout: nil, ids: shown.available,
        replacements: replacements), checkpoint)
    }
  }
}
