import Foundation
import Testing

@testable import DroneSupport

@Test func cellularHTTP() throws {
  let url = try #require(URL(string: "https://example.org/api/v1"))
  let payload = Data([123, 125])
  let id = UUID()
  func request(_ token: String) throws -> Data {
    try PreviewHTTP.request(
      base: url, scene: id, path: "/drone/versions", token: token, body: payload)
  }
  #expect(
    try String(decoding: request("test"), as: UTF8.self).hasPrefix(
      "POST /api/v1/scenes/" + id.uuidString.lowercased() + "/drone/versions HTTP/1.1\r\n"))
  #expect(throws: URLError.self) { try request("bad\r\nheader") }
  let chunked = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n"
  #expect(try PreviewHTTP.response(Data(chunked.utf8)) == payload)
  for text in [
    String(chunked.dropLast()), "HTTP/1.1 302 Found\r\n\r\n",
    "HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{",
  ] {
    #expect(throws: URLError.self) { try PreviewHTTP.response(Data(text.utf8)) }
  }
}
