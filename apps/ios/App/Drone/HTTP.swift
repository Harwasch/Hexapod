import Foundation

enum PreviewHTTP {
  /// Only these addresses, whatever a caller passes in.
  static func limit(_ method: String, _ path: String) -> Int? {
    switch (method, path) {
    case ("POST", "/drone"), ("POST", "/drone/versions"): return 150_000
    case ("POST", "/mission"): return 1_000_000
    case ("PUT", _):
      let parts = path.split(separator: "/", omittingEmptySubsequences: false)
      guard parts.count == 3, parts[0].isEmpty, parts[1] == "mission",
        UUID(uuidString: String(parts[2])) != nil
      else { return nil }
      return 150_000
    case ("POST", _):
      let parts = path.split(separator: "/", omittingEmptySubsequences: false)
      guard parts.count == 4, parts[0].isEmpty, parts[1] == "mission", parts[3] == "answer",
        UUID(uuidString: String(parts[2])) != nil
      else { return nil }
      return 150_000
    default: return nil
    }
  }

  static func request(
    base: URL, scene: UUID, method: String = "POST", path endpoint: String, token: String,
    body: Data
  ) throws -> Data {
    guard base.scheme == "https", let host = base.host, base.port == nil || base.port == 443,
      base.user == nil, base.password == nil, base.query == nil, base.fragment == nil,
      let limit = limit(method, endpoint), (1...limit).contains(body.count),
      (1...8192).contains(token.utf8.count), token.utf8.allSatisfy({ (33...126).contains($0) }),
      host.utf8.allSatisfy({ (33...126).contains($0) })
    else { throw URLError(.badURL) }
    let prefix = base.path(percentEncoded: true).split(separator: "/").map { "/" + $0 }.joined()
    let path = prefix + "/scenes/" + scene.uuidString.lowercased() + endpoint
    let headers = [
      method + " " + path + " HTTP/1.1", "Host: " + host, "Connection: close",
      "Authorization: Bearer " + token, "Content-Type: application/json",
      "Content-Length: " + String(body.count), "", "",
    ]
    return Data(headers.joined(separator: "\r\n").utf8) + body
  }

  static func response(_ bytes: Data) throws -> Data {
    let error = URLError(.badServerResponse)
    let newline = Data([13, 10])
    guard bytes.count <= 262144, let split = bytes.range(of: newline + newline),
      let text = String(data: bytes[..<split.lowerBound], encoding: .utf8)
    else { throw error }
    let lines = text.lowercased().components(separatedBy: "\r\n")
    guard let status = lines.first, status.hasPrefix("http/1."),
      let code = status.split(separator: " ").dropFirst().first.flatMap({ Int($0) }),
      (200...299).contains(code)
    else { throw error }
    var data = bytes[split.upperBound...]
    if lines.contains("transfer-encoding: chunked") {
      var result = Data()
      while let end = data.range(of: newline) {
        guard let length = Int(String(decoding: data[..<end.lowerBound], as: UTF8.self), radix: 16),
          (0...262144).contains(length)
        else { throw error }
        data = data[end.upperBound...]
        guard data.count >= length + 2, data.dropFirst(length).starts(with: newline) else {
          throw error
        }
        if length == 0 { return result }
        result.append(data.prefix(length))
        data = data.dropFirst(length + 2)
      }
      throw error
    }
    if let line = lines.first(where: { $0.hasPrefix("content-length:") }),
      Int(line.dropFirst(15).trimmingCharacters(in: .whitespaces)) != data.count
    {
      throw error
    }
    return Data(data)
  }
}
