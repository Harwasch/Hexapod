/// One consumer requests one snapshot. While it is busy there is no demand,
/// hence no plane copies, queued frames or catch-up work on the camera thread.
public struct PreviewAdmission: Sendable {
  public enum Demand: Sendable {
    case place(after: Double)
    case stream(Level)
  }
  public struct Plan: Sendable {
    public let video, depth, mesh: Bool
  }
  public static let maxFPS = 15
  private var demand: Demand?
  private var pose, video, depth, mesh: Double?
  public init() {}

  public mutating func request(_ demand: Demand) { self.demand = demand }

  public mutating func take(at time: Double, recording: Bool,
    meshHz: @autoclosure () -> Int = 10, canMatch: @autoclosure () -> Bool = true) -> Plan?
  {
    guard let demand, time.isFinite, time >= 0 else { return nil }
    // Compare intervals at the camera clock's nanosecond resolution.
    func due(_ last: inout Double?, _ rate: Int) -> Bool {
      guard rate > 0 else { return false }
      if let last, ((time - last) * 1e9).rounded() < (1e9 / Double(rate)).rounded() {
        return false
      }
      last = time
      return true
    }
    switch demand {
    case .place(let after):
      guard time >= after || !recording else { return nil }
      self.demand = nil
      let sample = recording && canMatch()
      return Plan(video: sample, depth: sample, mesh: false)
    case .stream(let level):
      let p = level.preset
      guard due(&pose, p.poses) else { return nil }
      self.demand = nil
      return Plan(video: due(&video, min(Self.maxFPS, p.fps)), depth: due(&depth, p.depth),
        mesh: p.mesh && due(&mesh, meshHz()))
    }
  }
}
