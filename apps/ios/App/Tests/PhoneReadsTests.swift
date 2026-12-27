import Foundation
import Globe
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

// PhoneInstance ignores a stored value that is not a UUID.
private let phoneID = "6F0D3A52-6C0B-4B7E-9E55-0C1B2A3D4E5F"

private struct Instances: PhoneInstanceStore {
  func read(_ account: String) -> String? { phoneID }
  func write(_ value: String, for account: String) -> Bool { true }
}

private actor LockedServer: APITransport {
  var sent: [URLRequest] = []
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    sent.append(request)
    let signedIn = request.value(forHTTPHeaderField: "Authorization") == "Bearer k"
    return (Data(#"{"status":"complete","siteId":null}"#.utf8), HTTPURLResponse(
      url: request.url!, statusCode: signedIn ? 200 : 401, httpVersion: nil, headerFields: nil)!)
  }
}

@Suite struct PhoneReadsTests {
  let phone = PhoneInstance(store: Instances())
  let configuration = ServiceConfiguration(
    baseURL: URL(string: "https://api.example.invalid"), writeToken: "k")

  @Test func catalogReadsCarryTheKeyAndPhone() async throws {
    let server = LockedServer()
    let state = try await CatalogCaptureState.fetch(captureID: UUID(),
      baseURL: configuration.apiRoot!, transport: PhoneReads.Transport(
        configuration: configuration, phone: phone, inner: server))
    #expect(state.status == "complete")
    let request = try #require(await server.sent.first)
    #expect(request.httpMethod == "GET")
    #expect(request.value(forHTTPHeaderField: PhoneHistory.header) == phoneID)
  }

  @Test func aRefusedReadKeepsItsStatus() async {
    let locked = ServiceConfiguration(baseURL: configuration.baseURL)
    await #expect(throws: GlobeError.httpStatus(401)) {
      _ = try await PhoneReads.Transport(configuration: locked, phone: phone, inner: LockedServer())
        .get(locked.apiRoot!.appendingPathComponent("sites"))
    }
  }

  @Test func theKeyStaysOnOurAPI() {
    let storage = URL(string: "https://storage.example.invalid/splat.ply?signature=s")!
    let other = PhoneReads.request(storage, configuration: configuration, phone: phone)
    #expect(other.value(forHTTPHeaderField: "Authorization") == nil)

    let file = configuration.apiRoot!.appendingPathComponent("captures/a/splat.ply")
    var next = PhoneReads.request(file, configuration: configuration, phone: phone)
    #expect(PhoneReads.redirect(next, from: file).value(forHTTPHeaderField: "Authorization") == "Bearer k")
    next.url = storage
    let clean = PhoneReads.redirect(next, from: file)
    #expect(clean.url == storage)
    #expect(clean.value(forHTTPHeaderField: "Authorization") == nil)
    #expect(clean.value(forHTTPHeaderField: PhoneHistory.header) == nil)
  }
}
