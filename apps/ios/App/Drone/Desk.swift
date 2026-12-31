import DroneKit
import Foundation

/// The person's side of planning a flight: words in, an outline they can edit out. It holds no
/// permission. Only the slide under that outline makes one.
struct PlanDesk: Sendable, Equatable {
  enum Step: String, Sendable {
    case mission = "Mission"
    case listening = "Listening"
    case thinking = "Thinking"
    case unclear = "Not understood"
    case draw = "Draw edge"
    case walk = "Walk edge"
    case review = "Review"
    case remaining = "Next battery"
  }
  private(set) var step: Step
  var plan: FlightPlan
  var words = ""
  private(set) var walked = WalkedEdge()
  private var ticket: UUID?

  init(_ site: FlightSite) {
    step = .mission
    plan = FlightPlan(site)
  }

  /// What the last battery left, reviewed again.
  init(next: FlightPlan) {
    step = .remaining
    plan = next
  }

  var reviewing: Bool { step == .review || step == .remaining }

  mutating func listen() {
    guard step == .mission else { return }
    words = ""
    step = .listening
  }

  /// The words to send, with a ticket for the reply.
  mutating func submit() -> (id: UUID, words: String)? {
    words = words.trimmingCharacters(in: .whitespacesAndNewlines)
    guard step == .mission || step == .listening else { return nil }
    guard !words.isEmpty else {
      step = .mission
      return nil
    }
    let id = UUID()
    ticket = id
    step = .thinking
    return (id, words)
  }

  /// Late, or no longer waited for: not a word of it counts.
  mutating func receive(_ reply: PlanReply, for id: UUID) {
    guard step == .thinking, ticket == id else { return }
    ticket = nil
    if case .plan(let value) = reply, value.site == plan.site {
      plan = value
      step = .review
    } else {
      step = .unclear
    }
  }

  mutating func draw() {
    guard step == .unclear else { return }
    step = .draw
  }

  mutating func walk() {
    guard step == .unclear else { return }
    walked = WalkedEdge()
    step = .walk
  }

  mutating func pass(_ p: PlanPoint) { if step == .walk { walked.add(p) } }

  /// Done drawing or walking. An edge that leaves the room or crosses itself is not used.
  mutating func finish() {
    switch step {
    case .draw: step = .review
    case .walk: step = plan.outline(walked.points, source: .walked) ? .review : .unclear
    default: break
    }
  }

  /// False when there is nothing before this step.
  mutating func back() -> Bool {
    guard step != .mission, step != .remaining else { return false }
    ticket = nil
    step = .mission
    plan = FlightPlan(plan.site)
    return true
  }
}
