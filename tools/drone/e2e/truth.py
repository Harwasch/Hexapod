"""Install simulation-only truth parameters after compare verifies the pinned join."""

import json

import assumptions


def install(root):
    sim = root / "DroneSimulated"
    source = assumptions.HERE / "Sources/Sortie/Trial.swift"
    (sim / "Trial.swift").write_text(source.read_text().replace(
        "DEFAULT_INPUTS", json.dumps(assumptions.settings(), ensure_ascii=True)
    ))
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
        ("min(0.60, 3 * (ground + 1.2 - position.y))", '''min(Trial.value("climb_speed"), 3 * (ground + Trial.value("climb_height") - position.y))
      target.x += Trial.value("climb_draught")'''),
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
    velocity += step'''),
        ("nextSample = now + 0.049", 'nextSample = now + (1 / Trial.value("reading_hz") - 0.001)'),
    ],
    "Readings": [
        ("? 0.05 : 0.09", '? Trial.value("speed_room") : Trial.value("speed_outdoor")'),
        ("yawBias = 2 *", 'yawBias = Trial.value("yaw_bias") *'),
        ("? 1.5 : 4", '? Trial.value("yaw_grass") : Trial.value("yaw_wave")'),
        ("gaugeBias = noise.sample() * 1.5", 'gaugeBias = noise.sample() * Trial.value("gauge_bias")'),
        ("< -0.97", '< 2 * Trial.value("reading_loss") - 1'),
        ("< -0.96", '< 2 * Trial.value("late_fraction") - 1'),
        ("0.040 + 0.015 * rng.sample() + (late ? 0.22", 'Trial.value("reading_delay") + Trial.value("reading_jitter") * rng.sample() + (late ? Trial.value("late_delay")'),
        ("drift + 0.12 *", 'drift + Trial.value("yaw_noise") *'),
        ("speed[i] += 0.025", 'speed[i] += Trial.value("speed_wave")'),
        ("+ 0.015 * rng.sample()", '+ Trial.value("speed_noise") * rng.sample()'),
        ("put(speed[i], 18 + 2 * i, &motion)", '''let step = Trial.value("speed_step")
      put(step == 0.1 ? speed[i] : (speed[i] / step).rounded() * step, 18 + 2 * i, &motion)'''),
        ("pressure = 0.07", 'pressure = Trial.value("pressure_wave")'),
        ("32) + 0.02", '32) + Trial.value("pressure_noise")'),
        ("gimbal / deg + 0.35", 'gimbal / deg + Trial.value("gimbal_bias")'),
    ],
    "Spin": [
        ("0.003 + 0.0007 * t", 'Trial.value("spin_offset") + Trial.value("spin_drift") * t'),
        ("1 + 0.012 * rng.sample()", 'Trial.value("spin_scale") * (1 + Trial.value("spin_noise") * rng.sample())'),
    ],
}
