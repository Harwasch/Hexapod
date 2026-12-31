import DroneKit
import DroneMission
import Foundation

/// One request to the place's own address on the server.
protocol MissionWire: Sendable {
  func send(_ method: String, path: String, body: Data, seconds: Double) async throws -> Data
}

protocol MissionAdvisor: Sendable {
  func advise(_ request: MissionGuide.Request, mission: Mission, picture: CameraFrame?) async
    -> Data?
}

enum PlanReply: Sendable, Equatable {
  case plan(FlightPlan)
  /// Nothing usable came back in time. The person draws or walks the edge.
  case unclear(String?)
}

/// Turns words into a proposal, and events in flight into advice. Neither can confirm anything.
struct MissionService: MissionAdvisor {
  let start: PreviewStart
  /// Any connection, before the phone joins the drone.
  let ground: any MissionWire
  /// The drone's Wi-Fi has no internet.
  let flight: any MissionWire
  let jpeg: @Sendable (CameraFrame, Int) -> Data?
  var patience = 8.0

  func plan(_ words: String, site: FlightSite) async -> PlanReply {
    let text = String(words.trimmingCharacters(in: .whitespacesAndNewlines).prefix(800))
    guard !text.isEmpty else { return .unclear(nil) }
    let body = MissionBody(
      scanID: start.scanId, instruction: text,
      candidates: site.held.map { .init(area: $0, planNorth: site.planNorth) },
      phoneNorth: site.phoneNorth, heightLimit: site.ceiling)
    let seconds = patience
    let proposal = await within(seconds) {
      // The guide only answers about a registered scan. Registering twice gives the same one.
      _ = try await ground.send(
        "POST", path: "/drone", body: JSONEncoder().encode(start), seconds: seconds)
      let data = try await ground.send(
        "POST", path: "/mission", body: JSONEncoder().encode(body), seconds: seconds)
      return try JSONDecoder().decode(MissionProposal.self, from: data)
    }
    guard let proposal, let plan = FlightPlan(proposal, site: site) else {
      return .unclear(proposal?.prompt)
    }
    return .plan(plan)
  }

  func advise(_ request: MissionGuide.Request, mission: Mission, picture: CameraFrame?) async
    -> Data?
  {
    let photo = picture.flatMap { jpeg($0, 72_000) }
    guard
      let body = try? JSONEncoder().encode(
        MissionBody(
          scanID: start.scanId, request: request, mission: mission,
          pictures: photo.map { [$0] } ?? []))
    else { return nil }
    let seconds = patience
    return await within(seconds) {
      try await flight.send("POST", path: "/mission", body: body, seconds: seconds)
    }
  }
}
