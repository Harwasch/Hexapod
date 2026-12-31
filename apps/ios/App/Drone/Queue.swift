import Foundation
import Upload

/// Use Upload's persistent part ledger, staging and archive format. BundleUploader's
/// background URLSession cannot express this path policy, so its automatic pump never
/// sees this directory. The transport must also enforce the policy during each request.
protocol UnmeteredTransport: Sendable {
  func wifi() async -> Bool
  func api(_ method: String, path: String, body: Data) async throws -> Data
  func put(_ file: URL, to: URL) async throws -> String
}

struct DroneArchiveQueue {
  let transport: any UnmeteredTransport
  let scene: UUID
  let sensor: UUID?
  let scan: UUID
  var registration: Data? = nil

  private struct Match: Encodable {
    let scanId, sensorId: UUID
    let clips: [RecordingProof]
  }
  private struct Matched: Decodable {
    let captureId: UUID
    let clips: [Alignment]
  }
  private struct File: Decodable {
    let id: UUID
    let bytes: UInt64
    let status: String
    let uploadId: String?
  }
  private struct Register: Encodable {
    let partSize = 16 * 1024 * 1024
    let filename = "capture.hexcap"
    let contentType = "application/x-hex-capture"
    let bytes: UInt64
  }
  private struct Window: Decodable {
    struct Part: Decodable {
      let partNumber: Int
      let url: URL
    }
    let partSize: UInt64
    let partsTotal: Int
    let parts: [Part]
  }

  private func check() async throws {
    try Task.checkCancellation()
    guard await transport.wifi() else { throw DroneImportError.metered }
  }

  func upload(directory: URL, proofs: [RecordingProof]) async throws {
    guard (1...64).contains(proofs.count) else { throw DroneImportError.invalidMedia }
    let checked = try proofs.map { try $0.align() }
    let json = JSONEncoder()
    let decoder = JSONDecoder()
    let archive = directory.appendingPathComponent("capture.hexcap")
    let stateFile = directory.appendingPathComponent("upload.json")
    let identity = directory.appendingPathComponent("multipart.json")
    let attributes = try archive.resourceValues(forKeys: [
      .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey,
    ])
    guard attributes.isRegularFile == true, attributes.isSymbolicLink != true,
      let size = attributes.fileSize, size > 0
    else { throw DroneImportError.invalidMedia }
    var state = try UploadState(bundleID: scan, name: "Drone", totalBytes: UInt64(size))
    if FileManager.default.fileExists(atPath: stateFile.path) {
      state = try UploadState.load(from: stateFile)
      guard state.bundleID == scan, state.totalBytes == UInt64(size) else {
        throw UploadError.changedArchive
      }
      if state.uploadComplete { return }
    }
    try await check()
    let assigned: UUID
    if let sensor {
      assigned = sensor
    } else if let registration {
      struct Reply: Decodable { let sensorId: UUID }
      let data = try await transport.api(
        "POST", path: "scenes/" + scene.uuidString + "/drone", body: registration)
      assigned = try decoder.decode(Reply.self, from: data).sensorId
      try await check()
    } else {
      throw UploadError.invalidState
    }
    let reply = try await transport.api(
      "POST", path: "scenes/" + scene.uuidString + "/drone/match",
      body: json.encode(Match(scanId: scan, sensorId: assigned, clips: proofs)))
    let matched = try decoder.decode(Matched.self, from: reply)
    guard matched.clips == checked else { throw DroneImportError.unmatched }
    let capture = matched.captureId.uuidString
    guard state.captureID == nil || state.captureID == capture else {
      throw UploadError.changedArchive
    }
    state.captureID = capture
    let path = "captures/" + capture
    try await check()
    let registered = try await transport.api(
      "PUT", path: path + "/bundle-upload",
      body: json.encode(Register(bytes: state.totalBytes)))
    let remote = try decoder.decode(File.self, from: registered)
    guard remote.bytes == state.totalBytes,
      state.fileID == nil || state.fileID == remote.id.uuidString
    else { throw UploadError.changedArchive }
    state.fileID = remote.id.uuidString
    if remote.status == "complete" {
      state.storedInCloud = true
      try state.save(to: stateFile)
      return
    }
    guard let transfer = remote.uploadId, !transfer.isEmpty else { throw UploadError.invalidState }
    let transferID = try json.encode(transfer)
    if (try? Data(contentsOf: identity)) != transferID {
      state.completed.removeAll()
      state.partSize = nil
      try state.save(to: stateFile)
      try transferID.write(to: identity, options: .atomic)
    }
    let filePath = path + "/files/" + remote.id.uuidString
    while true {
      try await check()
      let next = try state.partSize == nil ? 1 : state.nextPart()
      guard let next else { break }
      let data = try await transport.api(
        "POST", path: filePath + "/parts",
        body: json.encode(["firstPartNumber": next, "count": 1]))
      let window = try decoder.decode(Window.self, from: data)
      let plan = try ChunkPlan(totalBytes: state.totalBytes, partSize: window.partSize)
      guard window.partsTotal == plan.count, let part = window.parts.first, part.partNumber == next,
        part.url.scheme == "https", part.url.host != nil, part.url.user == nil,
        part.url.password == nil,
        window.partSize <= 64 * 1024 * 1024,
        state.partSize == nil || state.partSize == window.partSize
      else { throw UploadError.invalidPlan }
      state.partSize = window.partSize
      let file = directory.appendingPathComponent(UUID().uuidString)
      defer { try? FileManager.default.removeItem(at: file) }
      try BundleUploader.materialize(plan.chunk(next), archive: archive, destination: file)
      try await check()
      let etag = try await transport.put(file, to: part.url)
      try state.acknowledge(part: next, etag: etag)
      try state.save(to: stateFile)
    }
    try await check()
    let done = try await transport.api(
      "POST", path: filePath + "/complete",
      body: json.encode(["parts": state.completed]))
    let result = try decoder.decode(File.self, from: done)
    guard result.id == remote.id, result.bytes == state.totalBytes, result.status == "complete"
    else { throw UploadError.invalidState }
    state.storedInCloud = true
    try state.save(to: stateFile)
  }
}
