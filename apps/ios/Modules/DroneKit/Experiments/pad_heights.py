"""Lowest heights at which the simulated pad view can prove clear ground.

Mirrors the guard's footprint and the simulator lens. Simulation only.
"""

from math import cos, hypot, pi, sin

HALF = 0.5 / (0.55 * 16 / 9)  # tangent of the short half-angle
SIDE = 0.5 / 0.55
BODY = hypot(0.14, 0.06, 0.14)
WIND, BRAKE = 0.45, 1.2
CASES = [(0.01, 0.01, 0.0), (0.01, 0.01, 0.06), (0.01, 0.02, 0.10), (0.02, 0.05, 0.10), (0.03, 0.05, 0.12)]


def stop(speed, age):
    return (0.35 + age) * speed + speed * speed / (2 * BRAKE)


def footprint(sigma, sigma_v, age, speed=0.0):
    """Body, 8 cm, three-sigma place, draught through the reaction, own stop."""
    drift = 3 * max(0.01, sigma_v)
    bound = 3 * max(0.01, sigma) + drift * age
    sweep = bound + WIND * age + (drift + WIND) * (0.35 + age)
    return BODY + 0.08 + sweep + stop(speed + hypot(0.05, 0.05), age)


def rear(pitch):
    """Ground seen behind the nadir, per metre of height."""
    a = -pitch
    return (HALF * sin(a) - cos(a)) / (sin(a) + HALF * cos(a))


def lowest(required, case, pitch=-1.48, down=0.0, back=0.0, side=0.0):
    """Lowest height in metres, or None up to the 2.2 m look limit."""
    speed = hypot(down, back, side)
    need = footprint(*case, speed)
    for mm in range(500, 2201):
        h = mm / 1000
        if required:  # one single frame must hold the measured square
            reach, need_here = rear(pitch) * (h - 0.03), need + 0.02
            wide = SIDE * (h - 0.03)
        else:  # map cells stay fresh for 0.5 s, less the picture age
            window = 0.5 - case[2]
            # The best earlier picture was higher, or further back.
            reach = rear(pitch) * (h + down * window) + back * window
            need_here = need
            wide = SIDE * h - side * window
        if reach >= need_here and wide >= need_here:
            return h
    return None


def main():
    text = lambda x: "none" if x is None else f"{x:.2f}"
    print(f"rear reach per metre: {rear(-1.48):.3f} at the pitch stop, {rear(-50 * pi / 180):.3f} at -50 deg")
    moves = [("still", {}), ("down 0.1", dict(down=0.1)), ("down 0.2", dict(down=0.2)),
             ("sideways 0.1", dict(side=0.1)), ("backwards 0.1", dict(back=0.1))]
    print("| Mode | Place σ m | Speed σ m/s | Age s |", " | ".join(m[0] for m in moves), "| -50 deg |")
    print("| --- |" + " ---: |" * (4 + len(moves)))
    for required in (False, True):
        for case in CASES:
            row = [text(lowest(required, case, **m[1])) for m in moves]
            row.append(text(lowest(required, case, pitch=-50 * pi / 180)))
            print("|", "picture" if required else "map only", "|", " | ".join(map(str, case)), "|", " | ".join(row), "|")


if __name__ == "__main__":
    main()
