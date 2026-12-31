import Foundation

/// Simulator-only bridge to the aircraft parser. No transport or command authority.
@_spi(Simulation) public struct SimulatedReceiver: Sendable {
  private var observations = Observations()

  public init() {}

  public mutating func receive(
    sequence: UInt16, motion: [UInt8], power: [UInt8], gimbal: [UInt8],
    recording: Bool, at time: Double
  ) -> Telemetry? {
    guard motion.count == 85, power.count == 10, gimbal.count == 50 else { return nil }
    var camera = [UInt8](repeating: 0, count: 60)
    camera[0] = recording ? 128 : 0
    camera[4] = 1
    let packets = [
      DUML(from: 3, to: 2, seq: sequence, set: 3, id: 0x55, body: power),
      DUML(from: 4, to: 2, seq: sequence, set: 4, id: 5, body: gimbal),
      DUML(from: 1, to: 2, seq: sequence, set: 2, id: 0x80, body: camera),
      DUML(from: 3, to: 14, seq: sequence, set: 3, id: 0x43, body: motion),
    ]
    var result: Telemetry?
    for frame in packets {
      guard let decoded = DUML.decode(frame.encode()) else { return nil }
      result = observations.receive(decoded, at: time)
    }
    return result
  }
}
