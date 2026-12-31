import Foundation

/// Assumed simulation contract, separate from stick braking. See Hold.md.
/// A delayed cancellation of k*U makes the gust displacement a sliding
/// integral of low-pass filtered air speed. Take both endpoints at their
/// extremes, including an unseen reversal and a doubled response delay.
package enum StationHold {
  package static let response = 0.35
  package static let authority = 6.0
  package static let floor = 0.06
  package static let restoration = 0.15

  static func excursion(residual: Double, delay: Double = 2 * response,
    available: Double = authority / 2) -> Double {
    guard residual.isFinite, residual >= 0, delay.isFinite, delay >= response,
      available.isFinite, available >= Draught.upper * Draught.airSpeed else { return .infinity }
    return Draught.reversal * delay + 2 * restoration * max(floor, residual)
  }
}
