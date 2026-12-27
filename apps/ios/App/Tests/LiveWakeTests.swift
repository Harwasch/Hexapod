import Foundation
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private actor WakeAPI: APITransport {
  var requests: [URLRequest] = []
  var status = 200

  func fail(_ status: Int) { self.status = status }

  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    requests.append(request)
    let body = Data(#"{"room":"up","services":"starting"}"#.utf8)
    return (body, HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
  }
}

@Test func foregroundWakesTheLiveStackOncePerInterval() async throws {
  let api = WakeAPI()
  let wake = LiveWake()
  let config = ServiceConfiguration(baseURL: URL(string: "https://api.example"), writeToken: "phone-key")
  let start = ContinuousClock.now
  let state = await wake.foreground(configuration: config, now: start, transport: api)
  #expect(state == LiveWake.State(room: "up", services: "starting"))
  let request = try #require(await api.requests.first)
  #expect(request.url?.absoluteString == "https://api.example/api/v1/live/wake")
  #expect(request.httpMethod == "POST")
  #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer phone-key")
  #expect(request.timeoutInterval == 10)
  #expect(await wake.foreground(configuration: config, now: start + .seconds(29), transport: api) == nil)
  #expect(await api.requests.count == 1)
  await api.fail(429)
  #expect(await wake.foreground(configuration: config, now: start + .seconds(30), transport: api) == nil)
  #expect(await api.requests.count == 2)
}

@Test func noWakeWithoutAnHTTPSRootOrAKey() async {
  let api = WakeAPI()
  for config in [
    ServiceConfiguration(baseURL: nil, writeToken: "k"),
    ServiceConfiguration(baseURL: URL(string: "http://api.example"), writeToken: "k"),
    ServiceConfiguration(baseURL: URL(string: "https://api.example"), writeToken: ""),
  ] {
    #expect(await LiveWake().foreground(configuration: config, transport: api) == nil)
  }
  #expect(await api.requests.isEmpty)
}
