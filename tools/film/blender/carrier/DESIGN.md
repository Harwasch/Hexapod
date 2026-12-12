# Field carrier: design notes (film concept, round 1)

The teleoperated carrier that the offer pages ("Field crew + teleoperated carrier") and mission control (Harrier,
Towhee) describe. It drives a crew of six hexapods from the hub to the work site, lets them off over a ramp, recharges
them in their bays, and can swap the rack for a chipper, cargo bed or sensor pod. This is a product concept for the film,
not an engineered vehicle. Every number below comes from `spec.py`, and `tests/test_carrier_spec.py` checks them.

## What changed from the landing's carrier

The landing draws a 2.0 × 1.2 m ATV with a 4 × 4 slot rack (16 small robots). The film's robot is bigger: 0.84 × 0.80
× 0.26 m when stowed, so that rack cannot hold it. The carrier keeps the landing's look (a warm hull, ATV-size tyres, a
tiered slot rack, a short sensor mast with a scan head) and sizes the rack for the real robot:

- one lane, three tiers, two bays per tier: **six hexapods**;
- **3.4 m long** without the hitch (3.5 m with it), **1.58 m wide** over the tyres, roof at 1.54 m, mast top at 1.98 m;
- it fits through a 20 ft container door (2.34 × 2.28 m) and parks inside the container (5.9 m long).

## Layout

| Part            | What                                                                                                                                                                                    |
| --------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Front module    | Battery low in the belly, power electronics, nose sensor band (lidar slot, stereo pair), corner lidars, headlamps, hood solar, sensor mast with scan head, GNSS and two teleop antennas |
| Centre joint    | A vertical steering pin (±42°) and an oscillation bearing (±12° roll) in one yoke, with two electric steering actuators                                                                 |
| Rear module     | Tub (lockers, robot chargers), the three-tier rack between the rear tyres, a solar roof, a rear sensor band and corner lidars                                                           |
| Tail-lift       | Two lead-screw columns. The platform folds up to close the rear, stops level at any tier, or tilts to the ground with a fold-out flap as a 21° ramp                                     |
| Safety, rigging | Four e-stops (two on the hood, two on the rear columns), tie-down rings at the corners, a front tow eye, a rear pin hitch, red tail lamps and white work lamps                          |

## Why centre articulation (and not skid steer)

- **Ground disturbance.** A skid steer turns by dragging its tyres sideways. On wet grassland that tears the turf,
  which is the habitat we are restoring. With a centre joint, the rear tyres follow the front tyres' tracks and nothing
  scrubs. Forestry forwarders use this layout for the same reason.
- **Slope and brush.** The oscillation joint keeps all four tyres loaded over hummocks and logs, so traction holds
  without a suspension. The heavy items (battery, rack floor) sit low, between the axles.
- **Turning.** With a centre joint, the radius to the outer tyre track is a·cot(θ/2) + track/2 + tyre/2 =
  0.95 · cot 21° + 0.65 + 0.14 = **3.3 m**. That is wider than a skid steer's turn on the spot. In brush the teleoperator
  backs and fills, and the hexapods do the close work anyway.
- **Why not 6 × 6.** Six wheels would only pay off above about 1 t, or on peat. Four 25 × 11-10 flotation tyres
  at 35 kPa carry 700 kg on a contact patch of about 490 cm² each (700 × 9.81 / 4 / 35 kPa), which is close to a person's
  footprint pressure.

## Mass budget

| Item                                             |      kg | Module |
| ------------------------------------------------ | ------: | ------ |
| Front frame, hull and skid plate                 |      55 | front  |
| Front wheels and tyres (2 × 18)                  |      36 | front  |
| Front hub drives (2 × 14)                        |      28 | front  |
| Battery, 12 kWh LFP (≈120 Wh/kg pack)            |     100 | front  |
| Power electronics, chargers, DC-DC               |      22 | front  |
| Perception, compute, radio, mast, lights         |      18 | front  |
| Hood solar (0.7 m²)                              |       9 | front  |
| Articulation joint and two steering actuators    |      24 | front  |
| Rear frame and tub                               |      60 | rear   |
| Rear wheels and tyres (2 × 18)                   |      36 | rear   |
| Rear hub drives (2 × 14)                         |      28 | rear   |
| Rack: posts, shelves, cradles, contacts          |      45 | rear   |
| Robot charge electronics (6 bays)                |       8 | rear   |
| Tail-lift and ramp flap                          |      40 | rear   |
| Roof solar (1.8 m²)                              |      20 | rear   |
| Fenders and panels                               |      15 | rear   |
| Wiring, hitch, tie-downs, misc                   |      20 | rear   |
| **Curb**                                         | **564** |        |
| Six hexapods (6 × 16: 12 kg host + arms and top) |      96 | rear   |
| Spares locker (seed, tools, spare packs)         |      40 | rear   |
| **Gross**                                        | **700** |        |

The centre of mass is 0.56 m high empty and 0.60 m loaded.

## Stability on a 30 % slope (16.7°)

Static tip angles come from tilting gravity until the centre of mass leaves the support polygon (`spec.tip_angle`):

| Case                                         | Side slope | Fore-aft |
| -------------------------------------------- | ---------: | -------: |
| Straight, empty                              |      49.1° |    53.6° |
| Straight, loaded                             |      47.2° |    45.3° |
| Fully articulated (42°), loaded              |      46.8° |    50.0° |
| Rear module alone (free oscillation), loaded |      45.2° |        - |
| Front module alone                           |      51.2° |        - |

The tests require tan(tip angle) ≥ 2 × tan(slope) in every case, so the worst case (45.2°, tan 1.01) has 3.4× margin
over 0.30. These are static numbers. Dynamic margin (a tyre dropping into a hole, braking downhill) is what the margin
is for. Traction on a 30 % slope needs μ ≥ 0.3, which dry grass gives easily. On wet clay it does not, so the operating
rule is to drive the fall line there.

## Battery, charging and runtime

12 kWh LFP (51.2 V, 235 Ah), with 90 % usable (10.8 kWh).

A site day: 6 km of travel, 300 m of cumulative climb, 10 hours on site, and each of the six hexapods recharged once
from empty.

| Load                                                      |      kWh |
| --------------------------------------------------------- | -------: |
| Rolling: C_rr 0.10 × 700 kg × 9.81 × 6000 m / 3.6 MJ      |     1.14 |
| Climbing: 700 × 9.81 × 300 m / 3.6 MJ (no regen credited) |     0.57 |
| Drive at the battery: (1.14 + 0.57) / 0.75                |     2.29 |
| Hotel (perception, compute, radio): 250 W × 10 h          |     2.50 |
| Robot recharge: 6 × 0.5 kWh / 0.92                        |     3.26 |
| Solar back: 2.5 m² × 21 % × 5 peak-sun h × 0.75           |    −1.97 |
| **Net**                                                   | **6.08** |

That leaves 44 % of the usable pack at the end of the day. Driving without a stop at 1.5 m/s on soft ground, loaded:
0.10 × 700 × 9.81 × 1.5 / 0.75 + 250 W = 1.62 kW, and 10.8 kWh / 1.62 kW = **6.7 h**, about 36 km. At the hub, a
6.6 kW onboard charger refills it in about 2 hours. Each bay's cradle rails carry the charge contacts (300 W per bay),
so the robots charge while they ride.

## Payload bay and boarding

- **Bay:** 0.90 × 0.90 m, 0.295 m clear height under the shelf above. A stowed hexapod is 0.84 × 0.78 × 0.26 m: its
  belly rests on two cradle rails (3 cm), its feet stand on the rubber mat, its knees are drawn up (femur lifted ≈ 87°)
  and both arms are folded flat. The test leaves 3 cm each side and 2.5 cm above it.
- **Boarding:** the lowest tier is reached over the ramp (21°: 0.50 m deck height over 0.90 m of platform plus a
  0.50 m flap). The upper tiers are reached by lifting the level platform to the tier and walking in. The platform is
  1.10 m wide, so a robot can use the ramp in its full 0.94 m stance. Inside the 0.90 m lane it walks with its feet
  drawn in to its stow width.
- **Alternates** on the same deck: chipper (housing, hopper, side chute), cargo bed (0.4 m walls), sensor pod (mast with
  a scan head).

## Assumptions (unverified)

- Component masses are class estimates (ATV/UTV, forwarder, LFP pack at ≈120 Wh/kg), not quotes.
- Rolling resistance of 0.10 on soft ground and a 0.75 drivetrain efficiency are typical figures, not measured ones.
- The hexapod's mass with arms (16 kg) and its 0.5 kWh pack are assumed; `hardware/arm/data/hexapod.yaml` gives 12 kg
  without the arm.
- The stability numbers are static and treat the vehicle as rigid, apart from the separate oscillating-module check.
  Tyre deflection and suspension compliance are ignored.
- Bay Area solar is taken as 5 peak-sun hours annual mean, derated for a flat mount and brush shade.
