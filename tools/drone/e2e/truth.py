"""Install simulation-only truth parameters after compare verifies the pinned join."""



def install(root):
    sim = root / "DroneSimulated"
    # Older aircraft have different equations. Never claim an override on them.
    if not (sim / "HomePlans.swift").is_file():
        return
    for file, changes in EDITS.items():
        path = sim / (file + ".swift")
        text = path.read_text()
        if text.startswith("// Trial inputs\n"):
            continue
        for old, new in changes:
            if old not in text:
                raise ValueError(f"Unreviewed {file} equation {old}")
            text = text.replace(old, new)
        path.write_text("// Trial inputs\n" + text)


EDITS = {
    "SimulatedDrone": [
        ("private var input = Sticks.neutral", """private var delayedSticks = [(Double, Sticks)]()
  private var input = Sticks.neutral"""),
        ("    input = .init(right: s.right", """    if Trial.value("command_delay") > 0 {
      delayedSticks.append((now + Trial.value("command_delay"), s))
      return
    }
    input = .init(right: s.right"""),
        ("let s = now - changed <= 0.25", """while let first = delayedSticks.first, first.0 <= now {
      (changed, input) = delayedSticks.removeFirst()
    }
    let s = now - changed <= Trial.value("neutral")"""),
        ("-1.5 * dt, min(1.5 * dt", '-Trial.value("gimbal_rate") * dt, min(Trial.value("gimbal_rate") * dt'),
        ("100 / profile.flightSeconds", '100 / Trial.value("battery")'),
        ("battery <= 10", 'battery <= Trial.value("low_battery")'),
        ("now - lostAt >= 2", 'now - lostAt >= Trial.value("failsafe")'),
        ("dt / 0.075", 'dt / Trial.value("stick_tau")'),
        ("dt / 0.12", 'dt / Trial.value("yaw_tau")'),
        ("    var target = V.zero", "    let climbing = flight == .takingOff\n    var target = V.zero"),
        ("min(0.60, 3 * (ground + 1.2 - position.y))", '''min(Trial.value("climb_speed"), 3 * (ground + Trial.value("climb_height") - position.y))'''),
        ("ground + 1.17", 'ground + (Trial.value("climb_height") - 0.03)'),
        ("? -0.42 : 0", '? -Trial.value("landing_speed") : 0'),
        ("      let rates = profile.fullStick\n", ""),
        ("(rates?.turn ?? 0)", 'Trial.value("turn")'),
        ("(rates?.forward ?? 0)", 'Trial.value("horizontal")'),
        ("(rates?.right ?? 0)", 'Trial.value("horizontal")'),
        ("(rates?.up ?? 0)", 'Trial.value("vertical")'),
        ("profile.speedCap", 'Trial.value("horizontal")'),
        ("0.007 * sin(now * 0.6))", '''0.007 * sin(now * 0.6)) * Trial.value("hold_wave")
      target.x += Trial.value("wind")'''),
        ("rng.sample()) * 0.018", 'rng.sample()) * Trial.value("hold_jitter")'),
        ("d < 0.47", 'd < Trial.value("wall_onset")'),
        ("(0.47 - d) * 0.25", '(Trial.value("wall_onset") - d) * Trial.value("wall_gain")'),
        ("velocity += (target - velocity) * (dt / 0.16)", '''var step = (target - velocity) * (dt / Trial.value("velocity_tau"))
    let braking = Trial.value("brake")
    if braking > 0 && flight == .flying {
      let speed = (velocity * velocity).sum().squareRoot()
      if speed > 0 {
        let axis = velocity / speed
        let excess = -(step * axis).sum() - braking * dt
        if excess > 0 { step += axis * excess }
      }
    }
    velocity += step
    if climbing, Trial.value("climb_draught") > 0 { velocity.x = Trial.value("climb_draught") }'''),
        ('  private var contact = false', '''  public private(set) var residual = Trial.Air()
  private var doorWind: (time: Double, speed: Double, rise: Double)?
  static func doorRate(elapsed: Double, speed: Double, rise: Double) -> Double {
    speed * (rise == 0 ? 1 : min(1, max(0, elapsed) / rise))
  }
  public func beginDoorWind(speed: Double, rise: Double) {
    if doorWind == nil { doorWind = (now, speed, rise) }
  }
  private var contact = false'''),
        ('    flight = .takingOff', '''    residual = Trial.Air()
    flight = .takingOff'''),
        ('    var step = (target - velocity)', '''    let landing = flight == .landing
    residual.apply(seed: world.seed, climbing: climbing, landing: landing, dt: dt, now: now,
      target: &target, yaw: &yaw, noise: &rng)
    if let wind = doorWind {
      target.x += Self.doorRate(elapsed: now - wind.time, speed: wind.speed, rise: wind.rise)
    }
    var step = (target - velocity)'''),
        ('    let old = position\n    position += velocity * dt', '''    if landing && Trial.value("landing_residual") == 0 {
      velocity.x = 0
      velocity.z = 0
    }
    let old = position
    position += velocity * dt'''),
        ('      yawSpeed = 0\n    }\n  }\n\n  private func deliver()', '''      yawSpeed = 0
    }
    residual.observe(climbing: climbing, landing: landing, contact: contact,
      grounded: flight == .grounded, offset: position - world.launch.position)
  }

  private func deliver()'''),
        ("nextSample = now + 0.049", 'nextSample = now + (1 / Trial.value("reading_hz") - 0.001)'),
    ],
}
