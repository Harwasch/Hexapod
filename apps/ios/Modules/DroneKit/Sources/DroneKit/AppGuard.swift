extension MissionControls {
  /// The app knows one ceiling, the measured room's. The outline and the drone share the spin's own
  /// coordinates, so nothing is lost tying one to the other.
  public static func app(ceiling: Double) -> MissionControls {
    MissionControls(aircraftCeiling: ceiling, legalCeiling: ceiling, tieError: 0)
  }
}

extension FlightGuard {
  /// The guard exactly as the app flies it. The app and the tests of this package both call this, so
  /// a setting the app forgets is missing in the tests too. `clock` only counts for a simulated drone.
  public static func app(
    drone: any Drone, controls: MissionControls?, clock: (@Sendable () -> Double)? = nil
  ) -> FlightGuard {
    FlightGuard(drone: drone, controls: controls, clock: clock)
  }
}
