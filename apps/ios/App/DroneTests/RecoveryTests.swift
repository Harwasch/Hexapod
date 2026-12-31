#if os(Linux) && DEBUG
  import Foundation
  import Testing

  @testable import DroneKit
  @testable import DroneSupport

  private actor SilentRadio: Neo2BLE, Neo2UDP {
    func open() throws -> AsyncStream<Data> { throw DroneFailure.notConnected }
    func open(host: String, port: UInt16) throws -> AsyncStream<Data> {
      throw DroneFailure.notConnected
    }
    func join(ssid: String, passphrase: String) throws { throw DroneFailure.notConnected }
    func write(_ message: Data) throws { throw DroneFailure.notConnected }
    func send(_ datagram: Data) throws { throw DroneFailure.notConnected }
    func close() {}
  }

  /// The real guard and Neo 2 adapter with the record of a flight that never ended, and no drone to
  /// answer. Only the person can say it is on the ground.
  @Test func onTheGroundReleasesTheFlightRecord() async throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: file) }
    let record = RecoveryJournal(file: file)
    let journal = temporaryJournal()
    try journal.mark(.init(model: "DJI Neo 2", leg: 1))
    try record.mark([0, 0, 36] + [UInt8](repeating: 5, count: 20))
    let radio = SilentRadio()
    let rig = Aircraft(TestClock())
    let mission = DroneMission(
      aircraft: Neo2Drone(loopbackBLE: radio, loopbackUDP: radio, journal: record), tracking: rig,
      explorer: rig, decoder: rig, flow: .unresolved(leg: 1), journal: journal, ceiling: 3)
    let screen = Screen(mission)
    await mission.connect()
    try await eventually { await screen.stage == .unresolved }
    #expect(try record.pending() != nil && journal.pending() != nil)
    // Looking at it for a while releases nothing.
    try await Task.sleep(for: .seconds(1))
    #expect(try record.pending() != nil)
    try await eventually { await mission.confirmGround() }
    #expect(try record.pending() == nil)
    #expect(journal.pending() == nil)
    #expect(await mission.confirmGround() == false)
    try await mission.close()
  }
#endif
