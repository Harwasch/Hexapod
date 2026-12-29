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

@Test func pairingScannerKeepsReadingAfterAnUnknownCode() {
  #expect(PairingLink.Scan("other") == .rejected)
  #expect(PairingLink.Scan(nil) == .rejected)
  let link = "https://example.invalid/scan#\(UUID())/wo_pk_test/ABCD-2345"
  #expect(PairingLink.Scan(link) == .accepted(.pair("ABCD2345")))
}

@Test func pairingRefusesBusyCameraButCanDismissFinishedScan() {
  for phase: CapturePhase in [.starting, .recording(Date()), .paused(Date()), .stopping] {
    #expect(PairingLink.action(phase, requested: false, training: false, saved: false) == .failed)
  }
  let saved = CapturePhase.saved(URL(fileURLWithPath: "/scan"))
  #expect(PairingLink.action(saved, requested: false, training: true, saved: true) == .failed)
  #expect(PairingLink.action(.idle, requested: true, training: false, saved: false) == .failed)
  #expect(PairingLink.action(.idle, requested: false, training: false, saved: false, hasWriter: true) == .failed)
  #expect(PairingLink.action(saved, requested: false, training: false, saved: true) == .dismissAndPair)
  #expect(PairingLink.action(.idle, requested: false, training: false, saved: false) == .pair)
}

@Test(arguments: [false, true], [false, true])
func cameraLinkReachesItsPlaceOnce(cold: Bool, activityFirst: Bool) async throws {
  let place = UUID()
  let fragment = "\(place.uuidString.lowercased())/wo_pk_a-b_c/ABCD2345"
  let url = try #require(URL(string: "https://example.invalid/scan#" + fragment))
  #expect(url.fragment == fragment)
  let direct = PairingLink.Delivery.openURL(url)
  let activity = PairingLink.Delivery.browsingWeb(url)
  let first = activityFirst ? activity : direct
  let second = activityFirst ? direct : activity
  var inbox = PairingLink.Inbox()
  inbox.receive(first)
  if cold {
    #expect(inbox.take(active: false, ready: false) == nil)
    #expect(inbox.take(active: true, ready: false) == nil)
    inbox.receive(second)
    #expect(inbox.take(active: false, ready: true) == nil)
  }
  let next = inbox.take(active: true, ready: true)
  let destination = try #require(next)
  guard case .pair(let code) = destination else {
    Issue.record("The link did not open place pairing")
    return
  }
  let server = Laptop(status: 200, body: #"{"placeId":"\#(place)","name":"Kitchen"}"#)
  let config = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"))
  let paired = try await PairingHTTP.redeem(code, configuration: config,
    phone: PhoneInstance(store: MemoryInstances()), transport: server)
  #expect(paired.target.sceneID == place && paired.target.name == "Kitchen" && !paired.target.model)
  let requests = await server.requests
  #expect(requests.count == 1)
  let body = try #require(requests.first?.httpBody)
  #expect(try JSONSerialization.jsonObject(with: body) as? [String: String] == ["code": "ABCD2345"])
  inbox.receive(second)
  #expect(inbox.take(active: true, ready: true) == nil)
  inbox.redeemed(code)
  inbox.dismissed()
  // The second callback can also arrive after redemption has finished.
  inbox.receive(second)
  #expect(inbox.take(active: true, ready: true) == nil)
  inbox.receive(.openURL(URL(string: "https://example.invalid/scan#\(UUID())/wo_pk_other/ABCD5678")!))
  #expect(inbox.take(active: true, ready: true) == .pair("ABCD5678"))
}

@Test func refusedLinkCanBeScannedAgainAfterDismissal() {
  var inbox = PairingLink.Inbox()
  let url = URL(string: "https://example.invalid/scan#\(UUID())/wo_pk_other/ABCD5678")!
  inbox.receive(.browsingWeb(url))
  #expect(inbox.take(active: true, ready: true) == .pair("ABCD5678"))
  inbox.dismissed()
  inbox.receive(.openURL(url))
  #expect(inbox.take(active: true, ready: true) == .pair("ABCD5678"))
}

@Test func browsingWebNeedsTheWholeScanFragment() {
  var inbox = PairingLink.Inbox()
  inbox.receive(.browsingWeb(nil))
  inbox.receive(.browsingWeb(URL(string: "https://example.invalid/scan")))
  inbox.receive(.browsingWeb(URL(string: "https://example.invalid/scan#\(UUID())/wo_pk_key")))
  let approval = URL(string: "hex://authorize?code=ABCD2345")!
  inbox.receive(.browsingWeb(approval))
  #expect(inbox.take(active: true, ready: true) == nil)
  inbox.receive(.openURL(approval))
  #expect(inbox.take(active: true, ready: true) == .authorize("ABCD2345"))
}
