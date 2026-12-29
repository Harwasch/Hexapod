import Foundation
import LiveLink
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private actor Laptop: APITransport {
  let status: Int
  let body: String
  var requests: [URLRequest] = []
  init(status: Int, body: String = "") {
    self.status = status
    self.body = body
  }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    requests.append(request)
    return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
      headerFields: nil)!)
  }
}

private func defaults() -> UserDefaults {
  let name = "simple-flow-" + UUID().uuidString
  let store = UserDefaults(suiteName: name)!
  store.removePersistentDomain(forName: name)
  return store
}

@Test func theWebsitesCodeOpensTheAppAtItsPlace() {
  let place = "8d3f4f9a-6a40-4ea6-9d5e-0a5f0c1f2b3c"
  func read(_ text: String) -> PairingLink.Destination? { PairingLink.destination(URL(string: text)!) }
  #expect(read("https://example.com/scan#\(place)/wo_pk_a-b_c/ABCD2345") == .pair("ABCD2345"))
  #expect(read("https://example.com/scan#\(place)/wo_pk_a-b_c") == nil)
  #expect(read("https://example.com/scan#\(place)") == nil)
  #expect(read("https://example.com/scan") == nil)
  #expect(read("https://example.com/camera.html#\(place)/wo_pk_a/ABCD2345") == nil)
  #expect(read("http://example.com/scan#\(place)/wo_pk_a/ABCD2345") == nil)
}

@Test func pairingLinkReadsTheLaptopsQRCode() {
  #expect(PairingLink.code(from: URL(string: "hex://pair?code=ABCDEFGH")!) == "ABCDEFGH")
  #expect(PairingLink.code(from: URL(string: "HEX://PAIR?code=abcd-efgo")!) == "ABCDEFG0")
  #expect(PairingLink.code(from: URL(string: "hex://pair?code=short")!) == nil)
  #expect(PairingLink.code(from: URL(string: "hex://other?code=ABCDEFGH")!) == nil)
  #expect(PairingLink.code(from: URL(string: "https://pair?code=ABCDEFGH")!) == nil)
  #expect(PairingLink.normalize(" 1l1i 2345 ") == "11112345")
  #expect(PairingLink.normalize("ABCD-EFGU") == nil)
}

@Test func redeemingSendsTheCodeInTheBodyWithThePhoneID() async throws {
  let place = UUID()
  let laptop = Laptop(status: 200, body: #"{"placeId":"\#(place)","name":"Kitchen"}"#)
  let phone = PhoneInstance(store: MemoryInstances())
  let configuration = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"),
    writeToken: "key")
  let paired = try await PairingHTTP.redeem("abcd-efgh", configuration: configuration, phone: phone,
    transport: laptop)
  #expect(paired == PairedPlace(placeId: place, name: "Kitchen"))
  #expect(paired.target.sceneID == place && paired.target.name == "Kitchen" && !paired.target.model)
  let request = try #require(await laptop.requests.first)
  #expect(request.url?.path == "/api/v1/places/pairing/redeem")
  #expect(request.url?.query == nil)
  #expect(request.httpMethod == "POST")
  #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer key")
  #expect(UUID(uuidString: request.value(forHTTPHeaderField: PhoneHistory.header) ?? "") != nil)
  let body = try #require(request.httpBody)
  #expect(try JSONSerialization.jsonObject(with: body) as? [String: String] == ["code": "ABCDEFGH"])
}

@Test func spentAndBadCodesNeverReachTheNetworkTwice() async throws {
  let configuration = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"))
  let spent = Laptop(status: 404)
  await #expect(throws: PairingError.invalid) {
    try await PairingHTTP.redeem("ABCDEFGH", configuration: configuration,
      phone: PhoneInstance(store: MemoryInstances()), transport: spent)
  }
  let down = Laptop(status: 503)
  await #expect(throws: PairingError.unavailable) {
    try await PairingHTTP.redeem("ABCDEFGH", configuration: configuration,
      phone: PhoneInstance(store: MemoryInstances()), transport: down)
  }
  let unused = Laptop(status: 200)
  await #expect(throws: PairingError.invalid) {
    try await PairingHTTP.redeem("bad", configuration: configuration, transport: unused)
  }
  #expect(await unused.requests.isEmpty)
}

@Test func browserApprovalIsSeparateFromPlacePairing() async throws {
  let url = URL(string: "hex://authorize?code=abcd-2345")!
  #expect(PairingLink.code(from: url) == nil)
  #expect(PairingLink.code(from: url, host: "authorize") == "ABCD2345")
  let laptop = Laptop(status: 204)
  let configuration = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"),
    writeToken: "key")
  try await PairingHTTP.authorize("abcd-2345", configuration: configuration,
    phone: PhoneInstance(store: MemoryInstances()), transport: laptop)
  let request = try #require(await laptop.requests.first)
  #expect(request.url?.path == "/api/v1/places/pairing/browser/approve")
  #expect(request.url?.query == nil)
  #expect(request.httpMethod == "POST")
  #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer key")
  #expect(request.value(forHTTPHeaderField: PhoneHistory.header) != nil)
  let body = try #require(request.httpBody)
  #expect(try JSONSerialization.jsonObject(with: body) as? [String: String] == ["code": "ABCD2345"])
}

@Test func testingToolsDefaultOff() {
  let store = defaults()
  #expect(!CameraExtras.enabled(CameraExtras.mode, in: store))
  #expect(!CameraExtras.enabled(CameraExtras.scanTools, in: store))
}

@Test func pairedPlaceNamesItsCard() {
  let store = defaults()
  let place = PairedPlace(placeId: UUID(), name: "Kitchen")
  PairingHTTP.remember(place, in: store)
  #expect(store.string(forKey: "hex.place." + place.placeId.uuidString) == "Kitchen")
}

@Test func cancelledPairingIgnoresALateSuccess() async throws {
  // A transport may complete even after the user has dismissed Pair.
  let laptop = Laptop(status: 200, body: #"{"placeId":"\#(UUID())","name":"Kitchen"}"#)
  let configuration = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"))
  let attempt = Task {
    withUnsafeCurrentTask { $0?.cancel() }
    return try await PairingHTTP.redeem("ABCDEFGH", configuration: configuration,
      phone: PhoneInstance(store: MemoryInstances()), transport: laptop)
  }
  await #expect(throws: CancellationError.self) { try await attempt.value }
}

@Test func qrRoutingAndBrowserDetailsNeverAutoApprove() async throws {
  #expect(PairingLink.destination(URL(string: "hex://authorize?code=ABCD2345")!) == .authorize("ABCD2345"))
  #expect(PairingLink.destination(URL(string: "hex://pair?code=ABCD2345")!) == .pair("ABCD2345"))
  #expect(PairingLink.destination(URL(string: "https://authorize?code=ABCD2345")!) == nil)
  #expect(PairingLink.destination(URL(string: "hex://authorize?code=ABCD2345&code=ABCD1234")!) == nil)
  let laptop = Laptop(status: 200, body: #"{"label":"Safari · Mac"}"#)
  let configuration = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"),
    writeToken: "key")
  let label = try await PairingHTTP.browserLabel("ABCD-2345", configuration: configuration,
    phone: PhoneInstance(store: MemoryInstances()), transport: laptop)
  #expect(label == "Safari · Mac")
  let requests = await laptop.requests
  #expect(requests.count == 1)
  let request = try #require(requests.first)
  #expect(request.url?.path == "/api/v1/places/pairing/browser/details")
  #expect(request.value(forHTTPHeaderField: PhoneHistory.header) != nil)
  #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer key")
}
