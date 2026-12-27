import Foundation

/// One JSON line per failed attempt, including PUTs that subsequently succeed.
public enum UploadDiagnostics {
  public enum Phase: String, Codable { case begin, parts, complete, refine }

  public static func file(in directory: URL) -> URL {
    directory.appendingPathComponent("upload-diagnostics.jsonl")
  }

  struct Entry: Codable {
    let time: Date
    let captureID: String
    let phase: Phase
    let part: Int?
    let httpStatus: Int?
    let urlError: Int?
    let reason: String
    let detail: String?
  }

  /// The Problem's machine-readable `code`, if the body is a Problem.
  static func code(_ data: Data) -> String? {
    (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["code"] as? String
  }

  /// Keep only problem messages, never raw response bodies, signed URLs, request
  /// headers, validation inputs or NSError descriptions (which can contain URLs).
  static func detail(_ data: Data, credential: String? = nil) -> String? {
    let message: String
    if let problem = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
      let errors = problem["errors"] as? [[String: Any]] ?? []
      let messages = errors.compactMap { $0["msg"] as? String }
      message = problem["detail"] as? String
        ?? (messages.isEmpty ? problem["title"] as? String ?? "" : messages.joined(separator: ", "))
    } else {
      // Object storage returns XML. Discard request IDs, canonical requests and signatures.
      let xml = String(decoding: data.prefix(4096), as: UTF8.self)
      guard let start = xml.range(of: "<Message>"),
        let end = xml[start.upperBound...].range(of: "</Message>") else { return nil }
      message = String(xml[start.upperBound..<end.lowerBound])
    }
    guard !message.isEmpty else { return nil }
    return String(redact(message, credential: credential).prefix(512))
  }

  private static func redact(_ message: String, credential: String?) -> String {
    var safe = message.replacingOccurrences(
      of: #"(?i)https?://\S+|bearer\s+\S+|(?:x-amz-\S+|token|signature)=\S+"#,
      with: "[redacted]", options: .regularExpression)
    if let credential, !credential.isEmpty {
      safe = safe.replacingOccurrences(of: credential, with: "[redacted]")
    }
    return safe
  }

  /// Keep the complete job error (including multiline tracebacks) outside the capture archive.
  public static func modelFailure(
    _ message: String, in directory: URL, captureID: String, credential: String?
  ) {
    append(Entry(time: Date(), captureID: captureID, phase: .refine, part: nil, httpStatus: nil,
      urlError: nil, reason: "model-reconstruct", detail: redact(message, credential: credential)),
      in: directory)
  }

  public static func record(
    _ error: any Error, in directory: URL, captureID: String, phase: Phase,
    part: Int? = nil, status: Int? = nil, response: Data? = nil
  ) {
    let reason: String
    var httpStatus = status
    var message: String?
    if case UploadError.http(let code, let detail) = error {
      httpStatus = code
      message = detail
      reason = "http"
    } else if let upload = error as? UploadError {
      reason = String(describing: upload)
    } else {
      reason = "\(type(of: error)) (\((error as NSError).code))"
    }
    let entry = Entry(time: Date(), captureID: captureID, phase: phase, part: part,
      httpStatus: httpStatus == 0 ? nil : httpStatus, urlError: (error as? URLError)?.errorCode,
      reason: reason, detail: message ?? response.flatMap { detail($0) })
    append(entry, in: directory)
  }

  private static func append(_ entry: Entry, in directory: URL) {
    do {
      let encoder = JSONEncoder()
      encoder.dateEncodingStrategy = .iso8601
      var data = try encoder.encode(entry)
      data.append(10)
      let url = file(in: directory)
      let manager = FileManager.default
      if !manager.fileExists(atPath: url.path) {
        try manager.createDirectory(at: directory, withIntermediateDirectories: true)
        try data.write(to: url, options: .withoutOverwriting)
      } else {
        let handle = try FileHandle(forWritingTo: url)
        defer { try? handle.close() }
        try handle.seekToEnd()
        try handle.write(contentsOf: data)
      }
    } catch {
      // Diagnostics are best-effort, especially when staging exhausted free space.
    }
  }
}
