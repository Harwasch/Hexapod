import Foundation
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

struct FeedServer: APITransport {
  let body: Data
  let suffix: String
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = try #require(request.url)
    #expect(url.path.hasSuffix(suffix))
    #expect(request.httpMethod == "GET")
    #expect(request.value(forHTTPHeaderField: "Authorization") != nil)
    return (body, try #require(HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)))
  }
}

@Test func cameraPicturesFollowSceneOwnershipAliasesAndVisibility() async throws {
  let scene = UUID(), camera = UUID(), old = UUID(), phone = UUID()
  let origin = URL(string: "https://example.invalid")
  let config = ServiceConfiguration(baseURL: origin, writeToken: UUID().uuidString)
  #expect(PlaceFeed(place: .single("local"), configuration: config) == nil)
  #expect(PlaceFeed(place: .scene(scene), configuration: ServiceConfiguration(baseURL: origin)) == nil)
  let feed = try #require(PlaceFeed(place: .scene(scene), configuration: config))
  let data = Data("""
    {"scene":{"id":"\(scene)"},"sensors":[
    {"id":"\(camera)","aliases":["\(old)"],"name":"Shelf","kind":"onvif","simulated":true},
    {"id":"\(phone)","name":"Mobile","kind":"phone"}],"elements":[
    {"id":"kf:\(old):1","class":"keyframe","layer":"photo","version":3,"createdAt":"2026-12-10T09:00:00.001Z"},
    {"id":"kf:\(camera):2","class":"keyframe","layer":"photo","version":4,"createdAt":"2026-12-09T09:00:00Z"},
    {"id":"kf:\(phone):3","class":"keyframe","layer":"photo","version":5,"createdAt":"2026-12-15T09:00:00Z"},
    {"id":"kf:\(camera):4","hidden":true,"class":"keyframe","layer":"photo","version":6,"createdAt":"2026-12-16T09:00:00Z"}]}
    """.utf8)
  let server = FeedServer(body: data, suffix: "/snapshot")
  let snapshot = try await feed.snapshot(using: server)
  #expect(snapshot.pictures.count == 1)
  let picture = try #require(snapshot.pictures.first)
  #expect(picture.id == camera && picture.version == 3 && picture.simulated)
  #expect(feed.preview(picture).url?.absoluteString.hasSuffix("/previews/3?max=480") == true)
  let other = try #require(PlaceFeed(place: .scene(UUID()), configuration: config))
  await #expect(throws: APIError.invalidResponse) { try await other.snapshot(using: server) }
}

@Test func pictureBytesMustFollowTheDepthGrid() {
  var data = Data("T2KF".utf8) + Data([1, 0, 2, 0]) + Data(repeating: 0, count: 20)
  #expect(CameraPicture.jpeg(data) == nil)
  let jpeg = Data([0xff, 0xd8, 0xff, 0xd9])
  data.append(jpeg)
  #expect(CameraPicture.jpeg(data) == jpeg)
  data[4] = 161
  #expect(CameraPicture.jpeg(data) == nil)
}

@Test func placePanelsAreExclusiveAndSingleVisitsOpenTheirActions() {
  let row = CaptureRow(LocalCapture(directory: FileManager.default.temporaryDirectory
    .appendingPathComponent(UUID().uuidString), upload: nil))
  var route = PlaceRoute()
  let single = ScanPlace(id: .scene(UUID()), scans: [row])
  route.open(single)
  route.panel = .activity
  #expect(!route.sheetOpen)
  route.panel = .more
  #expect(route.sheetOpen)
  route.showScans(single)
  #expect(route.panel == .actions(row.id))
  route.panel = .picture(UUID())
  route.dismissSheet()
  route.closePanel()
  #expect(route.panel == .cameras && !route.sheetOpen)
  route.closePanel()
  #expect(route.panel == nil)
  route.showScans(ScanPlace(id: single.id, scans: []))
  #expect(route.panel == nil)
}

private struct AlertServer: APITransport {
  let method, path: String
  let expected: String?
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = try #require(request.url)
    #expect(url.path.hasSuffix(path))
    #expect(request.httpMethod == method)
    #expect(request.value(forHTTPHeaderField: "Authorization") != nil)
    #expect(request.httpBody == expected.map { Data($0.utf8) })
    return (Data(), try #require(HTTPURLResponse(url: url, statusCode: 204, httpVersion: nil, headerFields: nil)))
  }
}

@Test func alertChangesOnlyWriteTheChosenRule() async throws {
  let id = UUID()
  let feed = try #require(PlaceFeed(place: .scene(UUID()), configuration: ServiceConfiguration(
    baseURL: URL(string: "https://example.invalid"), writeToken: UUID().uuidString)))
  let path = "/alerts/\(id)"
  let add = AlertServer(method: "POST", path: "/alerts", expected: #"{"text":"Door"}"#)
  try await feed.change(.save(" Door ", nil), using: add)
  await #expect(throws: APIError.invalidResponse) { try await feed.change(.save(" ", nil), using: add) }
  try await feed.change(.save("Bell", id), using:
    AlertServer(method: "PATCH", path: path, expected: #"{"text":"Bell"}"#))
  try await feed.change(.notify(id, false), using:
    AlertServer(method: "PATCH", path: path, expected: #"{"notify":false}"#))
  try await feed.change(.remove(id), using: AlertServer(method: "DELETE", path: path, expected: nil))
}
