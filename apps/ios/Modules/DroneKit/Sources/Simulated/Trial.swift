import Foundation

/// One immutable set per simulator process. The build stages this file into
/// DroneSimulated only. No guard, controller or tracker imports this model.
public enum Trial {
  public struct Record: Codable, Sendable {
    public let sha256: String
    public let overrides: [String: Double]
  }
  private struct Inputs: Decodable {
    let sha256: String
    let overrides, values: [String: Double]
  }
  private static let config: Inputs = {
    if let raw = ProcessInfo.processInfo.environment["SORTIE_INPUTS"] {
      return try! JSONDecoder().decode(Inputs.self, from: Data(raw.utf8))
    }
    // Generated for a simulator launched without a Python runner (including iOS).
    let embedded = #"""
    {"overrides":{},"sha256":"1517b2220ec3156872f7c8ea4898dd1733470a9b4553ca8b3522b5c850eaf597","values":{"angle_step":0.1,"attitude_noise":0.25,"battery":720,"bitrate":0,"brake":0,"camera_ms":30,"camera_sigma":0.01,"climb_draught":0,"climb_height":1.2,"climb_position_error":0.005,"climb_speed":0.6,"climb_yaw_error":0.017453292519943295,"closed_room":0.12,"command_delay":0,"confirmed_pad":1.31,"crf":21,"cx":0.5,"cy":0.5,"decode_ms":8,"depth_noise":0,"dim_light":0.02,"failsafe":2,"file_floor_m":0.35,"file_width":3840,"fitted_depth":0.025,"fitted_dropout":0.1,"fx":0.55,"fy":0.9777777777777779,"gain_target":112,"gain_tau":0.4,"gamma":2,"gap_ms":0,"gauge_bias":1.5,"gauge_noise":0.35,"gimbal_bias":0.35,"gimbal_max":1.05,"gimbal_min":-1.48,"gimbal_rate":1.5,"guard_tick":50,"gust_duration":0.65,"gust_period":2,"gust_x":0.34,"gust_z":-0.12,"gusts":0,"half_height":0.06,"half_length":0.14,"half_width":0.14,"height":270,"height_bias_period":32,"height_step":0.1,"hold_jitter":0.018,"hold_wave":1,"horizontal":3,"indoor_signal":0.0439453125,"installed_height":54,"installed_length":167,"installed_width":171,"landing_residual":1,"landing_speed":0.42,"late_delay":0.22,"late_fraction":0.02,"late_jitter":0.1,"legacy_air":0,"legacy_picture":0,"loss_per_mille":1,"low_battery":10,"mass":160,"native_picture_delay":0.1,"native_picture_period":0.059,"neutral":0.25,"nominal_4k":2160,"packet_bytes":1250,"pitch_noise":0.12,"pose_drift":0,"pose_scale":1,"pressure_noise":0.02,"pressure_wave":0.07,"radio_min":25,"radio_span":30,"read_noise":4,"reading_delay":0.04,"reading_hz":20,"reading_jitter":0.015,"reading_loss":0.015,"readout":0.012,"reserve":0.2,"satellite_sigma":1.2,"score_hz":4,"shutter_daylight":0.00125,"shutter_dim":0.03333333333333333,"shutter_room":0.008333333333333333,"speed_bias_period":23,"speed_noise":0.015,"speed_outdoor":0.09,"speed_room":0.05,"speed_step":0.1,"speed_wave":0.025,"spin_drift":0.0007,"spin_dropout":0.05,"spin_heading":0.0004,"spin_noise":0.012,"spin_offset":0.003,"spin_range":5,"spin_scale":1,"step":0.01,"stick_tau":0.075,"still_delta":40,"still_motion":0.25,"still_weight":0.82,"tone_contrast":3.0,"tone_detail":0.18,"tone_floor":18.0,"tone_radius":18,"track_min":24,"track_span":16,"transition_reaction":0.35,"tum_rpy_lock":0.027149321266968326,"turn":1,"turn_dropout":0,"velocity_tau":0.16,"vertical":0.8,"video_hz":10,"wall_gain":0.25,"wall_onset":0.47,"white":4096,"width":480,"wind":0,"wind_after_hover":0,"wind_factor":0.012,"yaw_bias":2,"yaw_bias_period":37,"yaw_grass":1.5,"yaw_noise":0.12,"yaw_tau":0.12,"yaw_wave":4}}
    """#
    return try! JSONDecoder().decode(Inputs.self, from: Data(embedded.utf8))
  }()
  public static var record: Record { Record(sha256: config.sha256, overrides: config.overrides) }
  public static func value(_ key: String) -> Double { config.values[key]! }
  public static func int(_ key: String) -> Int { Int(value(key)) }
}

extension Trial {
  /// Residual motion after aircraft compensation. The phase and the contact
  /// latch are sampled on the integration clock, including the touchdown step.
  public struct Air: Sendable, Encodable {
    public let model = int("legacy_air") == 1 ? "legacy-flying-only" : "through-touchdown-v1"
    public private(set) var airborneSeconds = 0.0
    public private(set) var horizontalMetres = 0.0
    public private(set) var landedOutsideConfirmedSpace: Bool?
    public private(set) var contactPhase: String?
    public private(set) var contactSeconds: Double?
    public private(set) var gustSeconds = 0.0
    private var reachedHover = false

    mutating func apply(
      seed: UInt64, climbing: Bool, landing: Bool, dt: Double, now: Double,
      target: inout SIMD3<Double>, yaw: inout Double, noise: inout Noise
    ) {
      airborneSeconds += dt
      if !climbing && !landing { reachedHover = true }
      guard model != "legacy-flying-only", reachedHover || int("wind_after_hover") == 0 else { return }
      let steady = value("wind")
      let separate = climbing && value("climb_draught") > 0
      guard steady > 0 || int("gusts") == 1 || separate else { return }
      // No consumption of the aircraft or sensor stream for the gust schedule.
      var choice = Noise(state: seed ^ 0x4c91_9032)
      let period = value("gust_period")
      let phase = (choice.sample() + 1) * 0.5 * period
      if climbing || landing {
        target.x += steady
        target += SIMD3(0.006 * sin(now), 0.019 * cos(2.7 * now), 0.007 * sin(now * 0.6))
          * value("hold_wave")
        target += SIMD3(noise.sample(), noise.sample(), noise.sample()) * value("hold_jitter")
      }
      if int("gusts") == 1,
        (airborneSeconds + phase).truncatingRemainder(dividingBy: period) < value("gust_duration")
      {
        target += SIMD3(0.34, 0, -0.12)
        gustSeconds += dt
      }
      if climbing {
        let fraction = max(0, target.y) / value("climb_height")
        let angle = choice.sample() * Double.pi
        let bias = choice.sample() * value("climb_position_error")
        target += SIMD3(cos(angle), 0, sin(angle)) * (bias * fraction)
        yaw += choice.sample() * value("climb_yaw_error") * fraction * dt
      }
      if landing {
        target.x *= value("landing_residual")
        target.z *= value("landing_residual")
      }
    }

    mutating func observe(
      climbing: Bool, landing: Bool, contact: Bool, grounded: Bool, offset: SIMD3<Double>
    ) {
      horizontalMetres = hypot(offset.x, offset.z)
      if contact && contactPhase == nil {
        contactPhase = climbing ? "climb" : landing ? "landing" : "flying"
        contactSeconds = airborneSeconds
      }
      if grounded { landedOutsideConfirmedSpace = horizontalMetres > value("confirmed_pad") }
    }
  }
}
