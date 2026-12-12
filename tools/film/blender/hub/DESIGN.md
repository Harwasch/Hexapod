# The Hub: Rangehand field operating base

A look-dev concept for the film, not an engineering release. Every number below is in `hub/spec.py`, which the model
and the tests (`tools/film/blender/tests/test_hub_spec.py`) read. Anything marked **assumed** is a reasonable figure
that nobody has measured or quoted yet.

## What it is

A standard 20 ft shipping container, fitted out as the fleet's home on a ranch. It is delivered on a tilt-deck truck
and set on four timber cribs. One person then opens the doors, lowers the carrier ramp, swings the two solar wings out,
raises the mast and lets the dish point itself. Inside there is a lane for the wheeled carrier and five bays where the
hexapods park on charging plates. The drone lands on a pad on the roof.

## Which box: the container, not the trailer

The landing page shows two options: a 20 ft ISO container or a 16 ft trailer box. The film shows the container.

| Point     | 20 ft container (hero)                                                                                                                    | 16 ft trailer box                                                                                                      |
| --------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Transport | Any rollback or tilt-deck truck, or a crane truck. ISO corner castings give standard tie-down and lift points.                            | Towed by a ranch pickup. Needs a 7,000 lb+ hitch and brakes.                                                           |
| Setup     | About 20 min to drop off. Cribs must be levelled first (the gravel pad).                                                                  | About 10 min: unhitch, drop four jacks.                                                                                |
| Ramp      | Floor 0.31 m up, so a 2.0 m ramp is **8.9°**.                                                                                             | Deck 0.98 m up, so even a 3.0 m ramp is **19°**, over the carrier's assumed 15° limit. It needs a 3.8 m ramp.          |
| Space     | 5.90 m inside: five robot bays plus the power rack.                                                                                       | 4.75 m inside: three bays.                                                                                             |
| Permits   | In most California counties a container placed temporarily on agricultural land needs no building permit (**assumed**: check per county). | Needs plates, registration and brake inspections, and many counties treat a long-parked trailer as a structure anyway. |
| Security  | Corten steel, lock box over the cam locks, no wheels. Hard to steal or break into.                                                        | Thin skin, and it can be hitched up and towed away.                                                                    |

The trailer is the better choice where the base moves every few days. The film's story is a base that stays for a
season while the fleet works the ranch, so the container fits it better. The numbers to compare are in the
`VARIANTS` table; the model builds both (`variant="trailer"`).

## Dimensions

| Item                  | Value                                                                                                                                                  |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Box outside           | 6.058 × 2.438 × 2.591 m (ISO 668 1CC), tare about 2,200 kg                                                                                             |
| Box inside            | 5.898 × 2.352 × 2.393 m; door opening 2.343 × 2.280 m                                                                                                  |
| On the ground         | four crossed 75 mm timber cribs: box bottom 0.15 m up, floor 0.31 m up                                                                                 |
| Packed envelope       | 6.18 × 2.44 × 2.75 m (wings stowed flat on the roof, mast down): within the 2.59 m legal width; 3.85 m tall on a 1.1 m deck, under 4.11 m (13 ft 6 in) |
| Carrier lane          | 1.30 m wide along the −y wall, with a kerb rail; a charge coupler at the far end                                                                       |
| Robot bays            | five, 1.0 m pitch × 1.05 m deep, along the +y wall; a belly charge plate in each                                                                       |
| Parked robot          | 0.76 m long × 0.81 m wide (feet drawn in, body lowered to 0.17 m, arms folded): 0.24 m spare in depth, 0.19 m in width                                 |
| Shelves over the bays | 0.66 m (swap packs, two per bay), 1.26 m and 1.80 m (totes: tools, seed, flagging)                                                                     |
| Ramp                  | 2.0 × 1.30 m galvanised, cleated, orange edge lips; 8.9° deployed                                                                                      |
| Solar wings           | two, each 3 × 2 panels of 1722 × 1134 mm, 5.25 × 2.33 m; hinged at the roof edges, deployed 8° below horizontal                                        |
| Mast                  | three telescoping sections on the front wall; top 3.2 m above the roof (5.9 m above the ground)                                                        |
| Dish                  | 594 × 383 mm flat terminal on the roof strip in front of the stowed wings                                                                              |
| Drone pad             | 1.0 m square on the roof, 1.1 m from the door end, printed ring and two charge strips under the skids                                                  |
| Perimeter             | 16 × 11 m rope line on white stakes, open in front of the ramp                                                                                         |

## How the wings stow

Both wings stow flat on the roof, glass down, one on top of the other, so road grit never touches the glass and nothing
hangs over the sides. To deploy, each wing turns 188° about its roof-edge hinge: up, over the top and down outside. It
comes to rest 8° below horizontal (to shed rain and dust), held by two struts from the side wall. The struts sit clear
of the doors, which fold back flat against the side walls. Deployed, the wings leave the roof clear: their inner edges
are 1.21 m from the centre line, and the drone pad needs 0.5 m.

## Power

**Solar array.** 12 panels × 410 W (STC, **assumed** module) = **4.92 kWp**.

**Daily energy** = kWp × peak sun hours × 0.78 performance ratio × 0.98 for the opposite 8° tilts. Peak sun hours at
the oak bench (34.7° N, Santa Ynez Valley) are **assumed** NSRDB-class figures: 5.5 annual mean, 7.6 in June, 2.9 in
December.

| Season      | Arithmetic               | kWh/day  |
| ----------- | ------------------------ | -------- |
| Annual mean | 4.92 × 5.5 × 0.78 × 0.98 | **20.7** |
| June        | 4.92 × 7.6 × 0.78 × 0.98 | 28.6     |
| December    | 4.92 × 2.9 × 0.78 × 0.98 | 10.9     |

**Battery.** Six 51.2 V 100 Ah LFP rack modules: **30.7 kWh**, 276 kg, used to 90 %. An 8 kW 48 V inverter/charger
has a generator input.

**Loads on a working day** (all **assumed** until the robot, carrier and drone have measured figures):

| Load                                                                                  | kWh/day  |
| ------------------------------------------------------------------------------------- | -------- |
| Robots: five 1 kWh swap packs recharged (each robot's own solar top tops up the rest) | 5.0      |
| Carrier: half of a 12 kWh pack                                                        | 6.0      |
| Drone: 8 flights × 0.09 kWh                                                           | 0.7      |
| Satellite terminal, 60 W average                                                      | 1.4      |
| Compute and radios, 90 W                                                              | 2.2      |
| Cabinet fans, BMS, standby, 40 W                                                      | 1.0      |
| Lights at dusk and dawn                                                               | 0.3      |
| **Total**                                                                             | **16.6** |

On an average day the array makes about 25 % more than the fleet uses. In June it makes 70 % more. In December it falls
about 6 kWh a day short: run fewer carrier-days, or top up from a generator through the inverter's input. With no sun at
all, the bank carries the always-on loads (comms, compute, standby: 4.6 kWh/day) for **6 days**.

**Charging at once.** Five robots in the bays at 0.35 kW each (1 kWh in about 3 h), one on the outdoor mat, the carrier
at 3.3 kW on the lane coupler and the drone on its pad: about 5.5 kW in all, inside the inverter's 8 kW. Ten swap
packs charge on the shelf when the robots are out. A robot can also swap a pack at the outdoor cabinet in a minute
rather than wait three hours.

## Mass

| Item                               | kg        |
| ---------------------------------- | --------- |
| Box (tare)                         | 2,200     |
| 12 solar panels                    | 258       |
| Wing frames, hinges, struts        | 110       |
| Battery modules                    | 276       |
| Cabinets, inverter, compute        | 180       |
| Bay racking, shelves, chargers     | 220       |
| Ramp, mast, dish, weather station  | 140       |
| 10 swap packs                      | 75        |
| 5 robots (28 kg each, **assumed**) | 140       |
| Carrier (**assumed**)              | 450       |
| **Total, fully loaded**            | **4,049** |

That is within the payload of a class 6–7 rollback (about 6–9 t). Shipped empty of fleet, it is about 3,460 kg.

## Kit on and round the box

- **Comms.** A flat satellite dish on the roof, plus the mast: a sector panel for the fleet's radio link and two
  whips (LTE/LoRa).
- **Weather station.** An ultrasonic anemometer on the mast head and a louvred radiation shield on a side arm. Wind
  speed decides when the drone may fly.
- **Lights.** Two flood heads on the mast, an LED bar under each wing's outer edge, and ceiling strips over the lane and
  bays.
- **E-stop post.** At the ramp foot: graphite post, yellow housing, red mushroom head (ISO 13850 colours). It stops
  every robot, the carrier and the drone.
- **Operator shelf.** A fold-down shelf on the +y wall under the wing's shade, with a rugged laptop (dark screen, no UI),
  a case and a stool.
- **Outdoor charge mat.** A rubber mat with a belly plate beside the doors, and a swap cabinet holding four packs.
- **Perimeter.** White stakes with a grey rope. Pink stays reserved for the restoration flags and map pins.
- **Finish.** The robot's own palette: bone-white paint, graphite, one orange accent (the ramp's edge lips), rubber,
  solar cells under glass. No logos, names or markings.

## Assumed, to confirm

- The carrier's real size, mass, ramp limit and charge inlet (the stand-in is 2.0 × 1.2 × 1.5 m with a 15° limit).
- Robot mass (28 kg), pack size (1 kWh) and charge rate (0.35 kW).
- Panel model (410 W at this size) and the site's irradiance figures.
- County rules for a container on agricultural land.
- The robots' daily routine: the carrier backs out first, then the bay robots walk out down the same ramp. Robots in the
  inner bays cannot leave while the carrier is parked in the lane.
