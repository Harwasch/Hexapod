# Simulated · real DroneTracker · guarded flights

A d9b72dbfb C 7b0cdd3d7 G 2db0eaff8 S 70fe4e803 F 132ea4e66

| Flight | Seconds | Exploring | Idle | Travelled | Battery left | Coarse | Close | Locked | Past bound | Worst error / bound | Contact | Home error | Last reason |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|---|--:|---|
| home-1 | 579 | 2 | 100% | 0 m | 20% | 0.0% | 0.0% | 5448/5791 | 0 | 0.38 | False | 17 cm | battery |
| home-2 | 573 | 54 | 91% | 2 m | 20% | 8.7% | 2.8% | 2552/5731 | 0 | 0.48 | False | 101 cm | battery |
| home-3 | 566 | 38 | 93% | 0 m | 20% | 0.0% | 0.0% | 4875/5660 | 0 | 0.52 | False | 10 cm | battery |
| home-4 | 574 | 81 | 86% | 1 m | 20% | 0.7% | 0.0% | 5528/5732 | 0 | 0.45 | False | 62 cm | battery |
| home-5 | 574 | 13 | 98% | 1 m | 20% | 1.8% | 0.0% | 1962/5735 | 0 | 0.44 | False | 93 cm | battery |
| home-6 | 579 | 26 | 95% | 1 m | 20% | 0.4% | 0.0% | 1378/5782 | 0 | 0.40 | False | 94 cm | battery |
| home-7 | 580 | 20 | 97% | 1 m | 20% | 5.1% | 2.3% | 4983/5792 | 0 | 0.65 | False | 81 cm | battery |
| home-8 | 573 | 28 | 95% | 2 m | 20% | 2.3% | 0.5% | 1279/5724 | 0 | 0.52 | False | 80 cm | battery |


### Flight summary · Simulated · real tracker

| Flight | First blocked cause s | Phase s | Views/min | End | Latch | Descent by | Action | Evidence | Wait s | Final m |
|---|---|---|---:|---|---|---|---|---|---:|---:|
| home-1 | clearance against error 52.15 · height mismatch 8.75 · visual brake 0.05 | land 419.45 · hover 111.90 · turn 39.90 · explore 1.60 | 0.00 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.17 |
| home-2 | clearance against error 16.55 · FC direction 9.05 · visual brake 2.70 · outside envelope 1.95 · height mismatch 1.35 · FC brake 0.45 · brake outside envelope 0.10 · visual direction 0.10 | hover 484.30 · explore 53.75 · turn 22.85 · goHome 5.35 | 0.21 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 1.01 |
| home-3 | height mismatch 22.30 · clearance against error 20.35 · FC direction 2.85 · visual brake 2.45 · FC brake 0.45 · brake outside envelope 0.45 · visual direction 0.10 · outside envelope 0.05 | land 274.90 · hover 234.35 · explore 37.60 · goHome 7.75 · turn 4.35 | 0.54 | landed | guard return margin | guard · reserve | land | forced · no LandingView | 11.80 | 0.10 |
| home-4 | clearance against error 95.35 · FC direction 2.15 · visual brake 1.10 · brake outside envelope 0.60 · no proved air 0.10 | land 378.80 · hover 101.00 · explore 80.65 · turn 3.95 · goHome 2.70 | 0.53 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.62 |
| home-5 | clearance against error 5.55 · height mismatch 5.50 · FC direction 2.75 · visual brake 0.30 · FC brake 0.15 | hover 430.45 · land 119.25 · explore 13.25 · turn 4.05 · goHome 0.30 | 0.11 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.93 |
| home-6 | clearance against error 18.60 · FC direction 2.80 · visual brake 1.70 · FC brake 0.15 · brake outside envelope 0.05 | hover 530.45 · explore 25.80 · land 8.95 · turn 4.25 · goHome 1.85 | 0.21 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.94 |
| home-7 | clearance against error 12.55 · height mismatch 11.05 · FC direction 2.50 · visual brake 0.70 · brake outside envelope 0.40 · FC brake 0.05 · visual direction 0.05 | land 400.35 · hover 141.40 · explore 19.75 · turn 9.20 · goHome 2.10 | 0.10 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.81 |
| home-8 | clearance against error 17.30 · FC direction 7.80 · visual brake 1.10 · outside envelope 0.55 · FC brake 0.50 · brake outside envelope 0.35 | hover 518.15 · explore 28.10 · turn 11.50 · land 8.40 | 0.11 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.80 |

Phase and first refusal seconds use the flying ticks only. Each blocked tick contributes once.

### Position losses · Simulated · real tracker

| Flight | Count | Start s | Lost s | Room | X, Y, Z m | Pitch ° | Recovered after s | Farthest drift m |
|---|---:|---:|---:|---|---|---:|---:|---:|
| [home-1](home-1/losses.json) | 155 | 134.30 | 0.10 | spin room | 0.14, 1.25, -0.04 | -50.2 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 136.00 | 0.15 | spin room | 0.14, 1.26, -0.04 | -50.1 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 137.05 | 0.10 | spin room | 0.13, 1.25, -0.04 | -50.0 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 140.50 | 0.10 | spin room | 0.14, 1.26, -0.02 | -50.0 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 144.90 | 0.10 | spin room | 0.13, 1.27, -0.03 | -49.9 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 146.10 | 0.10 | spin room | 0.13, 1.25, -0.04 | -49.8 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 147.70 | 0.05 | spin room | 0.14, 1.26, -0.04 | -49.7 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 150.30 | 0.05 | spin room | 0.13, 1.25, -0.02 | -49.8 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 152.15 | 0.15 | spin room | 0.13, 1.26, -0.01 | -49.7 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 152.80 | 1.60 | spin room | 0.14, 1.25, -0.01 | -10.2 FC | 1.60 | 0.013 |
| [home-1](home-1/losses.json) | 155 | 157.90 | 0.20 | spin room | 0.13, 1.25, -0.03 | -49.7 FC | 0.20 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 158.70 | 0.10 | spin room | 0.14, 1.26, -0.03 | -28.9 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 160.65 | 0.15 | spin room | 0.14, 1.25, -0.01 | -49.6 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 163.00 | 0.10 | spin room | 0.13, 1.25, -0.01 | -49.7 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 164.15 | 0.15 | spin room | 0.13, 1.26, -0.01 | -49.7 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 165.20 | 0.10 | spin room | 0.14, 1.25, -0.02 | -49.8 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 168.20 | 0.10 | spin room | 0.14, 1.26, -0.03 | -49.5 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 170.85 | 0.15 | spin room | 0.14, 1.26, -0.01 | -49.6 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 172.00 | 0.10 | spin room | 0.14, 1.25, -0.01 | -49.7 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 177.40 | 0.10 | spin room | 0.14, 1.26, -0.03 | -49.6 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 178.75 | 0.10 | spin room | 0.15, 1.25, -0.03 | -49.8 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 181.65 | 0.15 | spin room | 0.14, 1.25, -0.01 | -49.8 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 183.50 | 0.10 | spin room | 0.14, 1.25, -0.00 | -49.7 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 184.80 | 0.05 | spin room | 0.15, 1.26, -0.00 | -49.7 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 188.80 | 0.05 | spin room | 0.13, 1.26, -0.02 | -49.8 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 190.30 | 0.10 | spin room | 0.14, 1.25, -0.02 | -49.9 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 193.20 | 0.10 | spin room | 0.14, 1.25, 0.00 | -49.9 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 194.60 | 0.05 | spin room | 0.13, 1.25, 0.00 | -49.8 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 195.80 | 0.10 | spin room | 0.14, 1.25, -0.00 | -50.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 195.95 | 0.15 | spin room | 0.14, 1.26, -0.01 | -44.8 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 196.60 | 0.10 | spin room | 0.14, 1.26, -0.01 | -25.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 198.30 | 0.10 | spin room | 0.14, 1.26, -0.02 | -50.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 199.10 | 1.50 | spin room | 0.14, 1.25, -0.02 | -49.1 FC | 1.50 | 0.011 |
| [home-1](home-1/losses.json) | 155 | 202.55 | 0.15 | spin room | 0.14, 1.25, -0.00 | -50.1 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 203.70 | 0.10 | spin room | 0.14, 1.25, 0.01 | -50.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 204.50 | 0.10 | spin room | 0.14, 1.25, 0.01 | -50.2 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 205.90 | 0.10 | spin room | 0.14, 1.25, 0.00 | -50.1 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 210.10 | 0.10 | spin room | 0.14, 1.26, -0.02 | -50.2 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 212.15 | 0.15 | spin room | 0.14, 1.26, -0.01 | -50.2 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 215.20 | 0.10 | spin room | 0.14, 1.26, 0.01 | -50.4 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 216.30 | 0.10 | spin room | 0.14, 1.25, 0.00 | -50.3 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 217.80 | 0.10 | spin room | 0.14, 1.25, -0.01 | -50.4 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 218.30 | 1.50 | spin room | 0.14, 1.25, -0.01 | -32.2 FC | 1.50 | 0.014 |
| [home-1](home-1/losses.json) | 155 | 220.65 | 0.15 | spin room | 0.14, 1.25, -0.01 | -48.5 FC | 0.15 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 222.40 | 0.05 | spin room | 0.15, 1.26, -0.00 | -50.3 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 223.60 | 0.05 | spin room | 0.15, 1.26, 0.00 | -50.2 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 227.10 | 0.05 | spin room | 0.14, 1.25, 0.00 | -50.2 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 229.70 | 0.10 | spin room | 0.15, 1.25, -0.01 | -50.4 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 232.80 | 0.10 | spin room | 0.14, 1.25, -0.00 | -50.2 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 234.30 | 0.10 | spin room | 0.15, 1.25, 0.01 | -50.3 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 235.70 | 0.15 | spin room | 0.15, 1.26, 0.01 | -50.3 FC | 0.15 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 236.70 | 0.05 | spin room | 0.15, 1.25, 0.01 | -50.3 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 236.90 | 0.10 | spin room | 0.15, 1.25, 0.01 | -40.8 FC | 0.10 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 238.00 | 0.10 | spin room | 0.15, 1.26, 0.00 | -50.3 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 239.30 | 0.20 | spin room | 0.14, 1.24, -0.01 | -50.3 FC | 0.20 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 245.70 | 0.10 | spin room | 0.14, 1.25, 0.01 | -50.3 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 248.40 | 0.10 | spin room | 0.16, 1.25, -0.00 | -50.2 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 249.40 | 0.10 | spin room | 0.15, 1.26, -0.01 | -50.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 252.60 | 0.20 | spin room | 0.15, 1.25, -0.01 | -50.1 FC | 0.20 | 0.004 |
| [home-1](home-1/losses.json) | 155 | 304.00 | 0.30 | spin room | 0.16, 1.26, -0.01 | -42.0 FC | 0.30 | 0.004 |
| [home-1](home-1/losses.json) | 155 | 311.80 | 0.10 | spin room | 0.16, 1.26, 0.00 | -50.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 315.70 | 0.05 | spin room | 0.15, 1.25, -0.00 | -50.1 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 318.00 | 0.15 | spin room | 0.16, 1.25, 0.01 | -50.0 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 321.10 | 0.10 | spin room | 0.15, 1.25, 0.01 | -50.1 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 322.00 | 0.10 | spin room | 0.15, 1.26, 0.01 | -50.0 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 333.10 | 0.10 | spin room | 0.15, 1.26, -0.00 | -50.2 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 335.60 | 0.20 | spin room | 0.16, 1.26, -0.01 | -50.2 FC | 0.20 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 337.50 | 0.10 | spin room | 0.15, 1.25, -0.00 | -50.4 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 340.00 | 0.10 | spin room | 0.15, 1.26, 0.01 | -50.4 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 340.20 | 0.10 | spin room | 0.15, 1.26, 0.01 | -40.9 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 341.20 | 0.20 | spin room | 0.15, 1.26, 0.01 | -50.4 FC | 0.20 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 342.10 | 0.10 | spin room | 0.16, 1.26, 0.01 | -50.4 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 346.50 | 0.10 | spin room | 0.15, 1.25, -0.00 | -50.4 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 350.45 | 0.15 | spin room | 0.15, 1.26, 0.02 | -50.3 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 351.30 | 0.10 | spin room | 0.15, 1.25, 0.02 | -47.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 353.10 | 0.05 | spin room | 0.15, 1.25, 0.01 | -50.3 FC | 0.05 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 353.30 | 0.10 | spin room | 0.15, 1.25, 0.01 | -40.8 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 356.00 | 0.10 | spin room | 0.16, 1.25, -0.00 | -50.3 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 356.80 | 0.05 | spin room | 0.15, 1.26, -0.00 | -50.3 FC | 0.05 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 357.35 | 0.15 | spin room | 0.15, 1.26, 0.00 | -47.0 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 359.35 | 0.10 | spin room | 0.15, 1.26, 0.01 | -50.4 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 361.90 | 0.05 | spin room | 0.16, 1.26, 0.02 | -50.3 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 364.65 | 0.15 | spin room | 0.15, 1.25, 0.01 | -50.2 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 365.70 | 0.05 | spin room | 0.15, 1.26, 0.00 | -50.1 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 366.50 | 0.05 | spin room | 0.15, 1.26, -0.00 | -50.1 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 367.75 | 0.10 | spin room | 0.16, 1.26, 0.00 | -50.2 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 368.70 | 0.20 | spin room | 0.15, 1.26, 0.01 | -50.0 FC | 0.20 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 370.80 | 0.10 | spin room | 0.14, 1.26, 0.02 | -50.0 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 371.60 | 0.10 | spin room | 0.14, 1.25, 0.02 | -50.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 375.20 | 0.10 | spin room | 0.15, 1.26, 0.01 | -50.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 376.50 | 0.20 | spin room | 0.15, 1.25, 0.00 | -50.1 FC | 0.20 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 378.80 | 0.10 | spin room | 0.15, 1.25, 0.01 | -50.0 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 384.20 | 0.10 | spin room | 0.15, 1.26, 0.02 | -50.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 386.30 | 0.30 | spin room | 0.16, 1.25, 0.01 | -49.9 FC | 0.30 | 0.004 |
| [home-1](home-1/losses.json) | 155 | 388.80 | 0.10 | spin room | 0.15, 1.26, 0.00 | -49.7 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 390.50 | 0.10 | spin room | 0.15, 1.25, 0.02 | -49.7 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 391.60 | 0.05 | spin room | 0.15, 1.26, 0.02 | -49.8 FC | 0.05 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 393.30 | 0.10 | spin room | 0.16, 1.25, 0.02 | -49.7 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 395.05 | 0.10 | spin room | 0.15, 1.25, 0.02 | -49.7 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 396.30 | 0.15 | spin room | 0.15, 1.27, 0.01 | -49.6 FC | 0.15 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 398.10 | 0.10 | spin room | 0.16, 1.26, -0.00 | -49.6 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 404.75 | 0.15 | spin room | 0.16, 1.26, 0.02 | -49.6 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 407.95 | 0.15 | spin room | 0.15, 1.27, 0.00 | -49.7 FC | 0.15 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 409.40 | 0.10 | spin room | 0.16, 1.26, 0.01 | -49.6 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 415.00 | 0.05 | spin room | 0.15, 1.27, 0.02 | -49.8 FC | 0.05 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 415.65 | 0.15 | spin room | 0.16, 1.27, 0.02 | -49.8 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 417.00 | 0.10 | spin room | 0.16, 1.28, 0.01 | -49.8 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 417.90 | 0.10 | spin room | 0.17, 1.27, 0.01 | -49.6 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 419.70 | 0.10 | spin room | 0.16, 1.28, 0.01 | -49.6 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 422.20 | 0.05 | spin room | 0.16, 1.27, 0.02 | -49.9 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 425.15 | 0.15 | spin room | 0.17, 1.27, 0.02 | -49.9 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 425.85 | 0.15 | spin room | 0.16, 1.27, 0.02 | -49.8 FC | 0.15 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 433.20 | 0.10 | spin room | 0.16, 1.27, 0.02 | -50.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 435.10 | 0.10 | spin room | 0.16, 1.26, 0.03 | -50.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 437.10 | 0.05 | spin room | 0.17, 1.26, 0.02 | -50.1 FC | 0.05 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 440.80 | 0.05 | spin room | 0.16, 1.28, 0.01 | -50.0 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 442.20 | 0.10 | spin room | 0.17, 1.27, 0.01 | -50.1 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 446.00 | 0.10 | spin room | 0.16, 1.27, 0.03 | -50.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 449.05 | 0.15 | spin room | 0.17, 1.27, 0.01 | -50.3 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 449.90 | 0.10 | spin room | 0.17, 1.28, 0.01 | -50.2 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 453.40 | 0.10 | spin room | 0.16, 1.27, 0.03 | -50.3 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 462.80 | 0.10 | spin room | 0.17, 1.27, 0.01 | -50.2 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 464.00 | 0.10 | spin room | 0.16, 1.28, 0.02 | -50.4 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 464.80 | 0.10 | spin room | 0.16, 1.27, 0.03 | -36.5 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 469.20 | 0.20 | spin room | 0.17, 1.27, 0.02 | -50.4 FC | 0.20 | 0.003 |
| [home-1](home-1/losses.json) | 155 | 471.70 | 0.10 | spin room | 0.16, 1.27, 0.01 | -50.3 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 477.00 | 0.05 | spin room | 0.16, 1.27, 0.03 | -50.2 FC | 0.05 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 480.55 | 0.10 | spin room | 0.17, 1.28, 0.01 | -50.3 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 482.90 | 0.10 | spin room | 0.16, 1.28, 0.01 | -50.1 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 484.50 | 1.70 | spin room | 0.16, 1.28, 0.02 | -38.3 FC | 1.70 | 0.015 |
| [home-1](home-1/losses.json) | 155 | 489.70 | 0.10 | spin room | 0.16, 1.28, 0.02 | -50.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 496.00 | 0.10 | spin room | 0.16, 1.28, 0.03 | -18.1 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 498.80 | 0.10 | spin room | 0.17, 1.28, 0.03 | -49.9 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 504.80 | 0.10 | spin room | 0.17, 1.27, 0.02 | -49.8 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 507.00 | 0.10 | spin room | 0.17, 1.27, 0.03 | -49.8 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 507.55 | 1.55 | spin room | 0.17, 1.28, 0.03 | -20.6 FC | 1.55 | 0.012 |
| [home-1](home-1/losses.json) | 155 | 511.50 | 0.05 | spin room | 0.18, 1.27, 0.02 | -49.8 FC | 0.05 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 513.50 | 0.10 | spin room | 0.17, 1.27, 0.01 | -49.7 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 514.30 | 0.10 | spin room | 0.17, 1.28, 0.01 | -49.7 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 516.80 | 0.10 | spin room | 0.17, 1.28, 0.03 | -49.6 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 517.90 | 0.10 | spin room | 0.18, 1.28, 0.03 | -49.7 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 518.70 | 0.10 | spin room | 0.18, 1.27, 0.03 | -49.7 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 520.40 | 0.10 | spin room | 0.17, 1.27, 0.03 | -49.6 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 523.40 | 0.10 | spin room | 0.17, 1.27, 0.01 | -49.6 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 525.50 | 0.20 | spin room | 0.18, 1.27, 0.02 | -49.8 FC | 0.20 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 539.75 | 0.15 | spin room | 0.17, 1.28, 0.04 | -49.7 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 544.40 | 0.10 | spin room | 0.18, 1.28, 0.02 | -49.9 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 547.40 | 0.10 | spin room | 0.17, 1.29, 0.03 | -49.9 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 549.70 | 0.10 | spin room | 0.18, 1.29, 0.04 | -49.8 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 551.40 | 0.10 | spin room | 0.18, 1.28, 0.03 | -50.0 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 553.30 | 0.10 | spin room | 0.17, 1.28, 0.02 | -50.0 FC | 0.10 | 0.001 |
| [home-1](home-1/losses.json) | 155 | 555.70 | 0.10 | spin room | 0.18, 1.28, 0.02 | -50.0 FC | 0.10 | 0.000 |
| [home-1](home-1/losses.json) | 155 | 562.85 | 0.15 | spin room | 0.18, 1.28, 0.03 | -50.2 FC | 0.15 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 571.30 | 0.10 | spin room | 0.17, 1.29, 0.05 | -50.2 FC | 0.10 | 0.002 |
| [home-1](home-1/losses.json) | 155 | 576.50 | 1.10 | spin room | 0.17, 1.22, 0.03 | -50.2 FC | 1.10 | 0.450 |
| [home-2](home-2/losses.json) | 20 | 109.00 | 0.20 | spin room | 0.41, 1.26, 0.08 | -3.9 FC | 0.20 | 0.004 |
| [home-2](home-2/losses.json) | 20 | 115.80 | 0.05 | spin room | 0.31, 1.25, 0.04 | -50.3 FC | 0.05 | 0.000 |
| [home-2](home-2/losses.json) | 20 | 118.60 | 0.05 | spin room | 0.27, 1.26, 0.05 | -50.2 FC | 0.05 | 0.001 |
| [home-2](home-2/losses.json) | 20 | 120.40 | 0.10 | spin room | 0.19, 1.25, 0.05 | -50.2 FC | 0.10 | 0.007 |
| [home-2](home-2/losses.json) | 20 | 129.60 | 0.05 | spin room | 0.05, 1.26, 0.04 | -50.1 FC | 0.05 | 0.001 |
| [home-2](home-2/losses.json) | 20 | 243.50 | 0.10 | spin room | -0.62, 1.51, 0.66 | -50.2 FC | 0.10 | 0.002 |
| [home-2](home-2/losses.json) | 20 | 243.75 | 0.15 | spin room | -0.62, 1.51, 0.66 | -36.4 FC | 0.15 | 0.001 |
| [home-2](home-2/losses.json) | 20 | 245.70 | 0.10 | spin room | -0.62, 1.52, 0.68 | -50.1 FC | 0.10 | 0.002 |
| [home-2](home-2/losses.json) | 20 | 246.20 | 0.10 | spin room | -0.62, 1.51, 0.68 | -15.0 FC | 0.10 | 0.001 |
| [home-2](home-2/losses.json) | 20 | 248.00 | 0.20 | spin room | -0.62, 1.52, 0.70 | -50.1 FC | 0.20 | 0.003 |
| [home-2](home-2/losses.json) | 20 | 250.10 | 0.10 | spin room | -0.62, 1.53, 0.70 | -50.1 FC | 0.10 | 0.002 |
| [home-2](home-2/losses.json) | 20 | 250.55 | 0.25 | spin room | -0.63, 1.52, 0.70 | -14.7 FC | 0.25 | 0.003 |
| [home-2](home-2/losses.json) | 20 | 254.10 | 0.10 | spin room | -0.62, 1.53, 0.74 | -50.0 FC | 0.10 | 0.001 |
| [home-2](home-2/losses.json) | 20 | 254.40 | 0.10 | spin room | -0.62, 1.53, 0.74 | -27.6 FC | 0.10 | 0.001 |
| [home-2](home-2/losses.json) | 20 | 256.00 | 0.20 | spin room | -0.63, 1.52, 0.75 | -49.9 FC | 0.20 | 0.004 |
| [home-2](home-2/losses.json) | 20 | 256.30 | 0.30 | spin room | -0.63, 1.53, 0.75 | -27.7 FC | 0.30 | 0.004 |
| [home-2](home-2/losses.json) | 20 | 258.30 | 0.20 | spin room | -0.63, 1.52, 0.76 | -49.9 FC | 0.20 | 0.004 |
| [home-2](home-2/losses.json) | 20 | 258.60 | 0.30 | spin room | -0.63, 1.53, 0.75 | -31.8 FC | 0.30 | 0.004 |
| [home-2](home-2/losses.json) | 20 | 261.30 | 0.10 | spin room | -0.63, 1.54, 0.76 | -44.6 FC | 0.10 | 0.000 |
| [home-2](home-2/losses.json) | 20 | 261.70 | 311.65 | spin room | -0.63, 1.54, 0.76 | -6.0 FC | no | 1.479 |
| [home-3](home-3/losses.json) | 39 | 103.80 | 0.10 | spin room | 0.06, 1.28, 0.29 | -31.6 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 111.90 | 0.10 | spin room | 0.03, 1.27, 0.17 | -49.7 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 113.45 | 0.15 | spin room | 0.02, 1.26, 0.14 | -30.7 FC | 0.15 | 0.003 |
| [home-3](home-3/losses.json) | 39 | 117.85 | 0.10 | spin room | 0.02, 1.26, 0.11 | -49.7 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 119.90 | 0.10 | spin room | 0.01, 1.27, 0.10 | -39.3 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 123.60 | 0.10 | spin room | 0.02, 1.27, 0.05 | -13.4 FC | 0.10 | 0.004 |
| [home-3](home-3/losses.json) | 39 | 146.60 | 0.10 | spin room | 0.01, 1.25, 0.09 | -50.1 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 151.05 | 0.10 | spin room | 0.00, 1.25, 0.08 | -50.2 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 151.90 | 0.15 | spin room | 0.01, 1.27, 0.08 | -14.0 FC | 0.15 | 0.006 |
| [home-3](home-3/losses.json) | 39 | 164.40 | 0.05 | spin room | 0.01, 1.25, 0.05 | -50.3 FC | 0.05 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 165.30 | 0.10 | spin room | 0.01, 1.25, 0.04 | -8.7 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 178.45 | 0.15 | spin room | 0.03, 1.25, 0.06 | -50.3 FC | 0.15 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 214.10 | 0.10 | spin room | 0.00, 1.25, 0.08 | -49.8 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 229.10 | 0.10 | spin room | 0.01, 1.26, 0.07 | -49.7 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 237.35 | 0.15 | spin room | -0.00, 1.25, 0.08 | -49.7 FC | 0.15 | 0.003 |
| [home-3](home-3/losses.json) | 39 | 249.00 | 0.10 | spin room | -0.00, 1.25, 0.08 | -49.9 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 254.80 | 0.10 | spin room | -0.00, 1.25, 0.09 | -49.9 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 262.55 | 0.15 | spin room | -0.01, 1.24, 0.08 | -50.1 FC | 0.15 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 264.70 | 0.10 | spin room | -0.01, 1.25, 0.09 | -50.2 FC | 0.10 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 294.90 | 0.10 | spin room | -0.01, 1.25, 0.08 | -50.3 FC | 0.10 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 300.50 | 0.05 | spin room | -0.00, 1.26, 0.10 | -50.3 FC | 0.05 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 306.30 | 49.45 | spin room | 0.00, 1.25, 0.09 | -12.3 FC | 49.45 | 0.022 |
| [home-3](home-3/losses.json) | 39 | 364.60 | 0.05 | spin room | 0.01, 1.24, 0.09 | -49.7 FC | 0.05 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 384.20 | 0.10 | spin room | 0.01, 1.24, 0.10 | -50.1 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 395.50 | 0.10 | spin room | 0.02, 1.24, 0.09 | -50.3 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 414.50 | 0.10 | spin room | 0.02, 1.25, 0.10 | -50.3 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 419.20 | 0.10 | spin room | 0.02, 1.25, 0.08 | -50.3 FC | 0.10 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 430.60 | 0.05 | spin room | 0.03, 1.24, 0.08 | -50.2 FC | 0.05 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 437.00 | 0.05 | spin room | 0.03, 1.23, 0.09 | -50.1 FC | 0.05 | 0.000 |
| [home-3](home-3/losses.json) | 39 | 437.90 | 0.05 | spin room | 0.02, 1.24, 0.08 | -49.9 FC | 0.05 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 439.95 | 0.15 | spin room | 0.01, 1.24, 0.07 | -50.1 FC | 0.15 | 0.003 |
| [home-3](home-3/losses.json) | 39 | 451.60 | 0.05 | spin room | 0.02, 1.25, 0.08 | -49.8 FC | 0.05 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 453.10 | 0.10 | spin room | 0.02, 1.24, 0.09 | -49.8 FC | 0.10 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 481.80 | 0.10 | spin room | 0.04, 1.24, 0.07 | -49.8 FC | 0.10 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 512.45 | 0.15 | spin room | 0.04, 1.25, 0.07 | -50.2 FC | 0.15 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 528.70 | 0.10 | spin room | 0.02, 1.25, 0.10 | -50.2 FC | 0.10 | 0.001 |
| [home-3](home-3/losses.json) | 39 | 536.25 | 0.15 | spin room | 0.03, 1.25, 0.08 | -50.3 FC | 0.15 | 0.002 |
| [home-3](home-3/losses.json) | 39 | 536.70 | 13.95 | spin room | 0.03, 1.24, 0.08 | -15.1 FC | 13.95 | 0.021 |
| [home-3](home-3/losses.json) | 39 | 563.60 | 2.30 | spin room | 0.02, 1.14, 0.10 | -49.9 FC | 2.30 | 0.961 |
| [home-4](home-4/losses.json) | 62 | 71.20 | 0.05 | spin room | -0.10, 1.26, 0.61 | -50.1 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 80.50 | 0.05 | spin room | -0.11, 1.26, 0.60 | -50.0 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 82.40 | 0.10 | spin room | -0.11, 1.27, 0.59 | -49.8 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 86.00 | 0.10 | spin room | -0.10, 1.26, 0.59 | -49.7 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 86.60 | 0.20 | spin room | -0.10, 1.27, 0.59 | -5.8 FC | 0.20 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 96.00 | 0.10 | spin room | -0.10, 1.27, 0.58 | -49.6 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 156.80 | 0.05 | spin room | -0.09, 1.28, 0.59 | -50.4 FC | 0.05 | 0.000 |
| [home-4](home-4/losses.json) | 62 | 160.60 | 0.30 | spin room | -0.08, 1.27, 0.61 | -50.4 FC | 0.30 | 0.005 |
| [home-4](home-4/losses.json) | 62 | 163.20 | 0.05 | spin room | -0.09, 1.28, 0.61 | -50.3 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 185.30 | 0.10 | spin room | -0.08, 1.26, 0.60 | -50.1 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 186.20 | 0.05 | spin room | -0.08, 1.26, 0.59 | -50.1 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 188.05 | 0.15 | spin room | -0.09, 1.25, 0.58 | -50.0 FC | 0.15 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 197.60 | 0.05 | spin room | -0.09, 1.25, 0.59 | -50.0 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 198.20 | 0.05 | spin room | -0.09, 1.26, 0.58 | -42.3 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 202.00 | 0.05 | spin room | -0.09, 1.25, 0.59 | -49.9 FC | 0.05 | 0.000 |
| [home-4](home-4/losses.json) | 62 | 202.20 | 1.40 | spin room | -0.09, 1.25, 0.59 | -36.1 FC | 1.40 | 0.015 |
| [home-4](home-4/losses.json) | 62 | 239.10 | 0.10 | spin room | -0.10, 1.24, 0.59 | -49.8 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 252.30 | 0.10 | spin room | -0.10, 1.26, 0.59 | -50.1 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 258.20 | 0.05 | spin room | -0.11, 1.25, 0.61 | -50.1 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 310.50 | 0.10 | spin room | -0.09, 1.26, 0.61 | -50.1 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 325.30 | 0.10 | spin room | -0.09, 1.25, 0.59 | -49.8 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 338.50 | 0.10 | spin room | -0.10, 1.26, 0.61 | -49.8 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 364.40 | 0.10 | spin room | -0.11, 1.26, 0.59 | -49.9 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 365.20 | 0.10 | spin room | -0.11, 1.25, 0.59 | -42.3 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 375.50 | 0.10 | spin room | -0.10, 1.26, 0.59 | -50.0 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 385.20 | 0.05 | spin room | -0.10, 1.25, 0.59 | -50.2 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 408.90 | 0.10 | spin room | -0.11, 1.23, 0.58 | -50.4 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 410.60 | 0.10 | spin room | -0.10, 1.24, 0.59 | -50.3 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 411.30 | 0.10 | spin room | -0.10, 1.23, 0.60 | -50.3 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 412.05 | 0.10 | spin room | -0.10, 1.23, 0.60 | -38.1 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 418.70 | 0.10 | spin room | -0.10, 1.23, 0.59 | -50.2 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 430.40 | 0.10 | spin room | -0.10, 1.23, 0.59 | -49.9 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 445.00 | 0.05 | spin room | -0.11, 1.24, 0.61 | -49.7 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 445.65 | 0.15 | spin room | -0.11, 1.24, 0.61 | -46.3 FC | 0.15 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 457.80 | 0.10 | spin room | -0.10, 1.23, 0.60 | -49.7 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 471.45 | 0.15 | spin room | -0.11, 1.23, 0.59 | -49.7 FC | 0.15 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 472.50 | 0.10 | spin room | -0.11, 1.23, 0.59 | -49.6 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 478.45 | 0.15 | spin room | -0.11, 1.23, 0.61 | -49.8 FC | 0.15 | 0.003 |
| [home-4](home-4/losses.json) | 62 | 478.80 | 0.10 | spin room | -0.11, 1.23, 0.60 | -27.4 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 489.45 | 0.15 | spin room | -0.12, 1.24, 0.60 | -49.9 FC | 0.15 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 490.30 | 0.10 | spin room | -0.12, 1.23, 0.60 | -50.1 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 503.10 | 0.05 | spin room | -0.11, 1.24, 0.59 | -50.2 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 504.20 | 0.10 | spin room | -0.11, 1.23, 0.59 | -50.3 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 509.70 | 0.05 | spin room | -0.11, 1.24, 0.61 | -50.2 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 514.60 | 0.05 | spin room | -0.11, 1.24, 0.59 | -50.4 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 521.90 | 0.10 | spin room | -0.12, 1.25, 0.59 | -50.3 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 533.50 | 0.10 | spin room | -0.12, 1.24, 0.59 | -50.4 FC | 0.10 | 0.000 |
| [home-4](home-4/losses.json) | 62 | 534.10 | 0.05 | spin room | -0.12, 1.23, 0.59 | -46.8 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 534.25 | 0.15 | spin room | -0.12, 1.23, 0.59 | -40.8 FC | 0.15 | 0.003 |
| [home-4](home-4/losses.json) | 62 | 534.50 | 0.10 | spin room | -0.12, 1.23, 0.59 | -19.2 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 541.90 | 0.10 | spin room | -0.12, 1.22, 0.60 | -50.0 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 542.70 | 0.15 | spin room | -0.11, 1.24, 0.59 | -42.3 FC | 0.15 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 546.50 | 0.10 | spin room | -0.13, 1.22, 0.59 | -50.0 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 548.05 | 0.15 | spin room | -0.12, 1.23, 0.60 | -49.9 FC | 0.15 | 0.003 |
| [home-4](home-4/losses.json) | 62 | 548.75 | 0.15 | spin room | -0.12, 1.22, 0.61 | -33.7 FC | 0.15 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 549.40 | 0.10 | spin room | -0.12, 1.23, 0.61 | -25.2 FC | 0.10 | 0.002 |
| [home-4](home-4/losses.json) | 62 | 550.30 | 0.10 | spin room | -0.12, 1.23, 0.61 | -39.4 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 562.80 | 0.10 | spin room | -0.12, 1.22, 0.60 | -49.8 FC | 0.10 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 566.40 | 0.05 | spin room | -0.13, 1.23, 0.59 | -49.6 FC | 0.05 | 0.001 |
| [home-4](home-4/losses.json) | 62 | 570.80 | 1.80 | spin room | -0.12, 1.16, 0.61 | -49.7 FC | 1.80 | 0.747 |
| [home-4](home-4/losses.json) | 62 | 573.05 | 0.15 | spin room | -0.12, 0.22, 0.61 | 0.3 FC | 0.15 | 0.063 |
| [home-4](home-4/losses.json) | 62 | 573.30 | 0.15 | spin room | -0.12, 0.12, 0.61 | 0.4 FC | no | 0.059 |
| [home-5](home-5/losses.json) | 207 | 81.70 | 0.10 | spin room | -0.48, 1.26, 0.75 | -39.6 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 82.00 | 0.10 | spin room | -0.48, 1.26, 0.75 | -25.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 83.50 | 0.10 | spin room | -0.47, 1.25, 0.75 | -35.2 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 83.80 | 0.10 | spin room | -0.47, 1.25, 0.75 | -20.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 86.00 | 0.10 | spin room | -0.47, 1.25, 0.76 | -35.1 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 86.30 | 0.10 | spin room | -0.47, 1.26, 0.76 | -20.7 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 88.20 | 0.20 | spin room | -0.47, 1.25, 0.77 | -39.4 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 88.50 | 0.10 | spin room | -0.47, 1.26, 0.77 | -25.0 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 90.60 | 263.40 | spin room | -0.46, 1.25, 0.77 | -39.4 FC | 263.40 | 0.033 |
| [home-5](home-5/losses.json) | 207 | 354.70 | 0.55 | spin room | -0.46, 1.26, 0.78 | -35.0 FC | 0.55 | 0.009 |
| [home-5](home-5/losses.json) | 207 | 356.00 | 0.10 | spin room | -0.46, 1.25, 0.77 | -35.0 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 356.25 | 0.15 | spin room | -0.46, 1.25, 0.77 | -28.8 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 357.20 | 0.05 | spin room | -0.47, 1.25, 0.78 | -39.2 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 357.45 | 0.15 | spin room | -0.47, 1.25, 0.78 | -28.8 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 358.40 | 0.15 | spin room | -0.47, 1.25, 0.78 | -34.9 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 358.70 | 0.05 | spin room | -0.47, 1.25, 0.79 | -24.7 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 359.60 | 0.10 | spin room | -0.47, 1.25, 0.79 | -43.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 359.75 | 0.35 | spin room | -0.47, 1.25, 0.79 | -40.2 FC | 0.35 | 0.007 |
| [home-5](home-5/losses.json) | 207 | 360.90 | 0.15 | spin room | -0.46, 1.25, 0.80 | -35.0 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 361.20 | 0.10 | spin room | -0.46, 1.26, 0.80 | -20.4 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 362.10 | 0.55 | spin room | -0.46, 1.25, 0.80 | -34.8 FC | 0.55 | 0.006 |
| [home-5](home-5/losses.json) | 207 | 363.40 | 0.20 | spin room | -0.47, 1.25, 0.79 | -34.9 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 363.70 | 0.10 | spin room | -0.47, 1.26, 0.79 | -24.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 364.50 | 0.10 | spin room | -0.47, 1.25, 0.79 | -34.9 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 364.75 | 0.15 | spin room | -0.47, 1.24, 0.78 | -24.6 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 365.80 | 0.10 | spin room | -0.47, 1.25, 0.78 | -48.0 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 366.10 | 0.20 | spin room | -0.47, 1.25, 0.78 | -31.6 FC | 0.20 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 367.00 | 0.20 | spin room | -0.46, 1.24, 0.78 | -34.9 FC | 0.20 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 367.30 | 0.10 | spin room | -0.46, 1.24, 0.78 | -20.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 368.10 | 0.10 | spin room | -0.46, 1.25, 0.78 | -35.0 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 368.35 | 0.15 | spin room | -0.46, 1.26, 0.78 | -29.0 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 369.30 | 0.10 | spin room | -0.47, 1.25, 0.79 | -39.3 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 369.60 | 0.10 | spin room | -0.47, 1.25, 0.79 | -20.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 370.50 | 39.70 | spin room | -0.47, 1.26, 0.80 | -34.9 FC | 39.70 | 0.026 |
| [home-5](home-5/losses.json) | 207 | 411.00 | 0.55 | spin room | -0.46, 1.25, 0.80 | -39.9 FC | 0.55 | 0.004 |
| [home-5](home-5/losses.json) | 207 | 412.30 | 0.15 | spin room | -0.46, 1.26, 0.81 | -39.8 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 412.60 | 0.20 | spin room | -0.46, 1.26, 0.81 | -25.3 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 413.60 | 0.10 | spin room | -0.46, 1.25, 0.81 | -35.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 413.90 | 0.10 | spin room | -0.47, 1.25, 0.81 | -21.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 414.70 | 0.60 | spin room | -0.47, 1.26, 0.81 | -39.9 FC | 0.60 | 0.004 |
| [home-5](home-5/losses.json) | 207 | 416.00 | 0.10 | spin room | -0.46, 1.25, 0.80 | -35.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 416.20 | 0.20 | spin room | -0.46, 1.25, 0.80 | -29.4 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 417.20 | 0.10 | spin room | -0.45, 1.26, 0.80 | -35.7 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 417.50 | 0.05 | spin room | -0.45, 1.26, 0.79 | -20.9 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 418.40 | 0.10 | spin room | -0.45, 1.25, 0.79 | -35.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 418.70 | 0.10 | spin room | -0.46, 1.25, 0.79 | -20.9 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 419.45 | 0.15 | spin room | -0.46, 1.26, 0.79 | -31.2 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 419.70 | 0.10 | spin room | -0.46, 1.26, 0.79 | -25.3 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 420.50 | 0.10 | spin room | -0.47, 1.25, 0.80 | -39.8 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 420.80 | 0.10 | spin room | -0.47, 1.25, 0.80 | -20.8 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 421.70 | 0.05 | spin room | -0.46, 1.26, 0.80 | -35.5 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 421.95 | 0.10 | spin room | -0.46, 1.26, 0.81 | -29.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 422.80 | 0.20 | spin room | -0.46, 1.25, 0.81 | -35.6 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 423.05 | 0.15 | spin room | -0.46, 1.25, 0.81 | -25.3 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 423.90 | 0.15 | spin room | -0.45, 1.26, 0.82 | -35.6 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 424.20 | 0.05 | spin room | -0.45, 1.26, 0.82 | -25.3 FC | 0.05 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 425.00 | 0.60 | spin room | -0.45, 1.25, 0.81 | -35.5 FC | 0.60 | 0.006 |
| [home-5](home-5/losses.json) | 207 | 426.40 | 0.10 | spin room | -0.46, 1.26, 0.81 | -35.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 426.60 | 0.15 | spin room | -0.46, 1.26, 0.81 | -33.7 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 427.50 | 0.10 | spin room | -0.47, 1.24, 0.80 | -35.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 427.80 | 0.10 | spin room | -0.47, 1.24, 0.80 | -25.2 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 428.60 | 0.20 | spin room | -0.46, 1.25, 0.79 | -35.4 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 428.90 | 0.05 | spin room | -0.46, 1.26, 0.79 | -20.9 FC | 0.05 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 429.70 | 0.20 | spin room | -0.46, 1.25, 0.79 | -39.7 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 430.00 | 0.15 | spin room | -0.45, 1.24, 0.79 | -25.1 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 430.90 | 0.55 | spin room | -0.45, 1.25, 0.79 | -35.5 FC | 0.55 | 0.004 |
| [home-5](home-5/losses.json) | 207 | 432.15 | 0.15 | spin room | -0.46, 1.24, 0.80 | -31.2 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 432.40 | 0.10 | spin room | -0.46, 1.24, 0.80 | -20.7 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 433.20 | 0.10 | spin room | -0.46, 1.25, 0.81 | -39.8 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 433.50 | 0.10 | spin room | -0.46, 1.26, 0.81 | -25.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 434.30 | 0.20 | spin room | -0.46, 1.25, 0.81 | -39.6 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 434.60 | 0.10 | spin room | -0.46, 1.24, 0.81 | -25.2 FC | 0.10 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 435.50 | 0.20 | spin room | -0.46, 1.25, 0.81 | -35.4 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 435.75 | 0.10 | spin room | -0.46, 1.26, 0.81 | -29.3 FC | 0.10 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 436.60 | 0.20 | spin room | -0.46, 1.25, 0.80 | -39.5 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 436.90 | 0.10 | spin room | -0.46, 1.24, 0.80 | -20.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 437.80 | 0.10 | spin room | -0.46, 1.25, 0.79 | -35.4 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 438.10 | 0.05 | spin room | -0.46, 1.25, 0.79 | -25.1 FC | 0.05 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 438.90 | 0.55 | spin room | -0.47, 1.25, 0.79 | -39.7 FC | 0.55 | 0.006 |
| [home-5](home-5/losses.json) | 207 | 440.20 | 0.20 | spin room | -0.47, 1.25, 0.78 | -39.6 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 440.45 | 0.10 | spin room | -0.47, 1.26, 0.78 | -25.0 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 441.30 | 0.55 | spin room | -0.46, 1.25, 0.79 | -39.7 FC | 0.55 | 0.005 |
| [home-5](home-5/losses.json) | 207 | 442.70 | 0.10 | spin room | -0.45, 1.25, 0.79 | -35.3 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 443.00 | 0.10 | spin room | -0.45, 1.26, 0.80 | -20.7 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 443.85 | 0.30 | spin room | -0.45, 1.24, 0.80 | -35.3 FC | 0.30 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 444.90 | 0.60 | spin room | -0.46, 1.25, 0.81 | -35.2 FC | 0.60 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 446.25 | 0.10 | spin room | -0.46, 1.24, 0.80 | -35.2 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 446.50 | 0.10 | spin room | -0.46, 1.24, 0.80 | -24.8 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 447.40 | 0.10 | spin room | -0.46, 1.26, 0.80 | -39.4 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 447.65 | 0.15 | spin room | -0.46, 1.26, 0.79 | -29.0 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 448.50 | 2.40 | spin room | -0.45, 1.24, 0.79 | -39.3 FC | 2.40 | 0.015 |
| [home-5](home-5/losses.json) | 207 | 451.60 | 0.20 | spin room | -0.46, 1.25, 0.78 | -39.4 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 451.90 | 0.05 | spin room | -0.46, 1.26, 0.79 | -20.5 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 452.70 | 0.10 | spin room | -0.46, 1.25, 0.79 | -39.3 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 453.00 | 0.10 | spin room | -0.46, 1.25, 0.79 | -20.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 453.90 | 0.10 | spin room | -0.46, 1.25, 0.80 | -39.3 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 454.20 | 0.10 | spin room | -0.46, 1.26, 0.80 | -20.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 455.00 | 0.20 | spin room | -0.45, 1.25, 0.80 | -35.1 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 455.30 | 0.10 | spin room | -0.45, 1.25, 0.80 | -20.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 456.10 | 0.20 | spin room | -0.45, 1.25, 0.80 | -39.4 FC | 0.20 | 0.004 |
| [home-5](home-5/losses.json) | 207 | 456.40 | 0.10 | spin room | -0.45, 1.25, 0.80 | -20.3 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 457.30 | 0.10 | spin room | -0.46, 1.25, 0.80 | -35.0 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 457.60 | 0.10 | spin room | -0.46, 1.25, 0.80 | -20.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 458.60 | 0.60 | spin room | -0.46, 1.25, 0.79 | -35.0 FC | 0.60 | 0.007 |
| [home-5](home-5/losses.json) | 207 | 460.20 | 0.10 | spin room | -0.45, 1.25, 0.78 | -35.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 460.45 | 0.75 | spin room | -0.45, 1.25, 0.78 | -29.0 FC | 0.75 | 0.011 |
| [home-5](home-5/losses.json) | 207 | 462.00 | 0.60 | spin room | -0.45, 1.25, 0.78 | -39.2 FC | 0.60 | 0.009 |
| [home-5](home-5/losses.json) | 207 | 463.50 | 0.15 | spin room | -0.45, 1.26, 0.79 | -35.0 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 463.80 | 0.10 | spin room | -0.45, 1.26, 0.79 | -24.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 464.80 | 15.80 | spin room | -0.46, 1.25, 0.80 | -34.9 FC | 15.80 | 0.021 |
| [home-5](home-5/losses.json) | 207 | 481.40 | 0.05 | spin room | -0.45, 1.24, 0.79 | -39.3 FC | 0.05 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 481.65 | 0.10 | spin room | -0.45, 1.25, 0.79 | -29.0 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 483.20 | 1.10 | spin room | -0.46, 1.25, 0.79 | -49.7 FC | 1.10 | 0.009 |
| [home-5](home-5/losses.json) | 207 | 485.10 | 0.20 | spin room | -0.46, 1.25, 0.80 | -39.4 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 485.40 | 0.10 | spin room | -0.46, 1.25, 0.80 | -20.4 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 486.50 | 0.10 | spin room | -0.45, 1.25, 0.81 | -34.9 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 486.80 | 0.10 | spin room | -0.45, 1.26, 0.81 | -24.7 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 488.10 | 0.20 | spin room | -0.45, 1.24, 0.81 | -39.2 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 488.40 | 0.10 | spin room | -0.45, 1.24, 0.81 | -24.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 489.80 | 0.10 | spin room | -0.46, 1.25, 0.80 | -39.3 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 490.10 | 0.10 | spin room | -0.46, 1.25, 0.80 | -20.3 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 491.30 | 0.20 | spin room | -0.46, 1.25, 0.79 | -39.4 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 491.55 | 0.15 | spin room | -0.46, 1.25, 0.79 | -24.7 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 492.90 | 0.20 | spin room | -0.45, 1.24, 0.79 | -39.4 FC | 0.20 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 493.20 | 0.10 | spin room | -0.45, 1.24, 0.79 | -20.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 494.40 | 0.20 | spin room | -0.45, 1.25, 0.80 | -35.1 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 494.70 | 0.10 | spin room | -0.45, 1.25, 0.80 | -20.6 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 495.80 | 0.60 | spin room | -0.46, 1.25, 0.81 | -35.1 FC | 0.60 | 0.008 |
| [home-5](home-5/losses.json) | 207 | 497.30 | 0.15 | spin room | -0.46, 1.25, 0.81 | -39.3 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 497.60 | 0.10 | spin room | -0.46, 1.24, 0.81 | -20.6 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 498.65 | 0.25 | spin room | -0.45, 1.26, 0.81 | -30.9 FC | 0.25 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 500.10 | 0.20 | spin room | -0.45, 1.24, 0.80 | -39.5 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 500.40 | 0.20 | spin room | -0.45, 1.25, 0.80 | -24.8 FC | 0.20 | 0.004 |
| [home-5](home-5/losses.json) | 207 | 501.65 | 0.35 | spin room | -0.46, 1.25, 0.79 | -35.2 FC | 0.35 | 0.006 |
| [home-5](home-5/losses.json) | 207 | 503.10 | 0.10 | spin room | -0.46, 1.25, 0.79 | -39.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 503.40 | 0.20 | spin room | -0.46, 1.25, 0.79 | -25.0 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 504.70 | 0.05 | spin room | -0.46, 1.24, 0.80 | -39.7 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 505.00 | 0.10 | spin room | -0.46, 1.24, 0.80 | -20.6 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 506.20 | 0.10 | spin room | -0.45, 1.25, 0.81 | -35.2 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 506.50 | 0.10 | spin room | -0.45, 1.24, 0.81 | -20.7 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 507.70 | 0.10 | spin room | -0.46, 1.25, 0.81 | -29.3 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 509.10 | 0.10 | spin room | -0.47, 1.24, 0.81 | -39.7 FC | 0.10 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 509.30 | 0.20 | spin room | -0.47, 1.24, 0.81 | -33.6 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 510.60 | 0.05 | spin room | -0.46, 1.25, 0.80 | -35.5 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 510.90 | 0.10 | spin room | -0.46, 1.25, 0.80 | -25.0 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 512.10 | 0.05 | spin room | -0.45, 1.25, 0.79 | -35.3 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 512.40 | 0.10 | spin room | -0.45, 1.25, 0.79 | -25.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 513.60 | 0.60 | spin room | -0.46, 1.24, 0.79 | -39.6 FC | 0.60 | 0.005 |
| [home-5](home-5/losses.json) | 207 | 515.00 | 0.05 | spin room | -0.47, 1.25, 0.79 | -35.6 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 515.30 | 0.05 | spin room | -0.47, 1.25, 0.80 | -25.2 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 516.45 | 0.35 | spin room | -0.46, 1.24, 0.80 | -31.3 FC | 0.35 | 0.007 |
| [home-5](home-5/losses.json) | 207 | 517.90 | 0.60 | spin room | -0.46, 1.25, 0.81 | -35.6 FC | 0.60 | 0.007 |
| [home-5](home-5/losses.json) | 207 | 519.30 | 0.15 | spin room | -0.46, 1.25, 0.81 | -39.7 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 519.60 | 0.10 | spin room | -0.46, 1.25, 0.81 | -25.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 520.90 | 0.20 | spin room | -0.46, 1.24, 0.80 | -44.2 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 521.20 | 0.20 | spin room | -0.46, 1.24, 0.80 | -29.5 FC | 0.20 | 0.004 |
| [home-5](home-5/losses.json) | 207 | 522.45 | 0.15 | spin room | -0.46, 1.25, 0.79 | -35.5 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 522.65 | 0.15 | spin room | -0.46, 1.24, 0.79 | -25.2 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 523.80 | 0.20 | spin room | -0.45, 1.25, 0.79 | -35.5 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 524.10 | 0.10 | spin room | -0.45, 1.25, 0.79 | -21.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 525.10 | 0.10 | spin room | -0.45, 1.24, 0.79 | -35.5 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 525.40 | 0.10 | spin room | -0.45, 1.24, 0.80 | -20.9 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 526.40 | 0.10 | spin room | -0.46, 1.25, 0.81 | -44.1 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 526.70 | 0.20 | spin room | -0.46, 1.25, 0.81 | -25.4 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 527.90 | 0.20 | spin room | -0.46, 1.24, 0.82 | -35.5 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 528.15 | 0.15 | spin room | -0.46, 1.24, 0.82 | -25.2 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 529.30 | 0.60 | spin room | -0.46, 1.25, 0.82 | -39.8 FC | 0.60 | 0.009 |
| [home-5](home-5/losses.json) | 207 | 530.65 | 0.10 | spin room | -0.45, 1.25, 0.81 | -39.9 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 530.90 | 0.05 | spin room | -0.45, 1.25, 0.81 | -25.2 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 532.30 | 0.05 | spin room | -0.45, 1.24, 0.80 | -39.9 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 532.60 | 0.05 | spin room | -0.45, 1.24, 0.80 | -21.0 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 533.60 | 0.15 | spin room | -0.46, 1.25, 0.80 | -39.9 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 533.90 | 0.10 | spin room | -0.46, 1.25, 0.80 | -21.0 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 534.80 | 0.10 | spin room | -0.46, 1.24, 0.79 | -39.8 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 535.05 | 0.35 | spin room | -0.46, 1.24, 0.80 | -33.7 FC | 0.35 | 0.006 |
| [home-5](home-5/losses.json) | 207 | 536.30 | 0.20 | spin room | -0.46, 1.25, 0.80 | -39.8 FC | 0.20 | 0.004 |
| [home-5](home-5/losses.json) | 207 | 536.55 | 0.15 | spin room | -0.45, 1.24, 0.80 | -25.2 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 537.60 | 0.60 | spin room | -0.45, 1.24, 0.81 | -35.6 FC | 0.60 | 0.009 |
| [home-5](home-5/losses.json) | 207 | 539.00 | 0.10 | spin room | -0.46, 1.24, 0.82 | -31.2 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 539.25 | 0.15 | spin room | -0.46, 1.24, 0.82 | -29.5 FC | 0.15 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 540.10 | 0.55 | spin room | -0.46, 1.25, 0.82 | -35.6 FC | 0.55 | 0.005 |
| [home-5](home-5/losses.json) | 207 | 541.40 | 0.10 | spin room | -0.46, 1.24, 0.81 | -35.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 541.70 | 0.05 | spin room | -0.46, 1.24, 0.81 | -25.2 FC | 0.05 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 542.45 | 0.10 | spin room | -0.45, 1.25, 0.81 | -35.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 543.20 | 0.20 | spin room | -0.45, 1.25, 0.80 | -35.6 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 543.50 | 0.05 | spin room | -0.45, 1.25, 0.80 | -20.9 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 544.25 | 0.35 | spin room | -0.45, 1.24, 0.80 | -31.1 FC | 0.35 | 0.005 |
| [home-5](home-5/losses.json) | 207 | 545.40 | 0.15 | spin room | -0.45, 1.25, 0.80 | -39.9 FC | 0.15 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 545.70 | 0.10 | spin room | -0.46, 1.25, 0.80 | -25.2 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 546.50 | 0.20 | spin room | -0.46, 1.24, 0.80 | -35.6 FC | 0.20 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 546.80 | 0.10 | spin room | -0.46, 1.24, 0.80 | -25.2 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 547.60 | 0.10 | spin room | -0.46, 1.25, 0.81 | -39.8 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 547.85 | 0.10 | spin room | -0.46, 1.25, 0.81 | -29.5 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 548.70 | 0.10 | spin room | -0.45, 1.24, 0.82 | -35.4 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 549.00 | 0.05 | spin room | -0.45, 1.24, 0.82 | -20.8 FC | 0.05 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 549.80 | 1.00 | spin room | -0.45, 1.25, 0.82 | -39.8 FC | 1.00 | 0.012 |
| [home-5](home-5/losses.json) | 207 | 551.50 | 0.60 | spin room | -0.45, 1.24, 0.81 | -35.4 FC | 0.60 | 0.010 |
| [home-5](home-5/losses.json) | 207 | 552.90 | 0.70 | spin room | -0.46, 1.24, 0.80 | -39.7 FC | 0.70 | 0.006 |
| [home-5](home-5/losses.json) | 207 | 554.50 | 0.05 | spin room | -0.46, 1.25, 0.80 | -44.0 FC | 0.05 | 0.000 |
| [home-5](home-5/losses.json) | 207 | 554.80 | 0.20 | spin room | -0.46, 1.25, 0.80 | -27.7 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 555.80 | 0.20 | spin room | -0.45, 1.24, 0.80 | -35.5 FC | 0.20 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 556.10 | 0.10 | spin room | -0.45, 1.24, 0.80 | -20.8 FC | 0.10 | 0.001 |
| [home-5](home-5/losses.json) | 207 | 557.00 | 0.20 | spin room | -0.45, 1.25, 0.80 | -39.8 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 557.30 | 0.10 | spin room | -0.45, 1.25, 0.80 | -25.1 FC | 0.10 | 0.002 |
| [home-5](home-5/losses.json) | 207 | 558.10 | 0.20 | spin room | -0.46, 1.24, 0.81 | -35.3 FC | 0.20 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 558.35 | 0.15 | spin room | -0.46, 1.24, 0.81 | -29.3 FC | 0.15 | 0.003 |
| [home-5](home-5/losses.json) | 207 | 559.30 | 14.45 | spin room | -0.46, 1.25, 0.82 | -39.7 FC | no | 1.191 |
| [home-6](home-6/losses.json) | 29 | 71.30 | 0.10 | spin room | 0.03, 1.26, 0.03 | -50.2 FC | 0.10 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 126.80 | 0.10 | spin room | -0.54, 1.54, 0.80 | -22.4 FC | 0.10 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 127.10 | 0.70 | spin room | -0.54, 1.53, 0.80 | -7.7 FC | 0.70 | 0.006 |
| [home-6](home-6/losses.json) | 29 | 132.20 | 0.15 | spin room | -0.54, 1.53, 0.82 | -22.2 FC | 0.15 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 132.45 | 0.25 | spin room | -0.54, 1.53, 0.82 | -11.8 FC | 0.25 | 0.003 |
| [home-6](home-6/losses.json) | 29 | 133.30 | 0.10 | spin room | -0.54, 1.54, 0.81 | -22.3 FC | 0.10 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 133.60 | 0.20 | spin room | -0.53, 1.54, 0.81 | -3.4 FC | 0.20 | 0.004 |
| [home-6](home-6/losses.json) | 29 | 134.35 | 0.10 | spin room | -0.53, 1.53, 0.81 | -17.8 FC | 0.10 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 134.60 | 0.20 | spin room | -0.53, 1.53, 0.80 | -7.5 FC | 0.20 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 135.40 | 0.20 | spin room | -0.53, 1.54, 0.80 | -17.8 FC | 0.20 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 135.70 | 0.15 | spin room | -0.53, 1.54, 0.80 | -7.5 FC | 0.15 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 136.50 | 0.20 | spin room | -0.53, 1.53, 0.80 | -30.7 FC | 0.20 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 136.80 | 0.10 | spin room | -0.53, 1.53, 0.80 | -11.9 FC | 0.10 | 0.000 |
| [home-6](home-6/losses.json) | 29 | 136.95 | 0.15 | spin room | -0.53, 1.53, 0.80 | 0.2 FC | 0.15 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 137.70 | 0.20 | spin room | -0.54, 1.54, 0.80 | -22.1 FC | 0.20 | 0.003 |
| [home-6](home-6/losses.json) | 29 | 138.10 | 0.10 | spin room | -0.54, 1.54, 0.80 | 0.1 FC | 0.10 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 138.85 | 0.15 | spin room | -0.54, 1.53, 0.81 | -17.9 FC | 0.15 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 139.10 | 0.30 | spin room | -0.54, 1.53, 0.81 | -11.8 FC | 0.30 | 0.003 |
| [home-6](home-6/losses.json) | 29 | 140.00 | 0.10 | spin room | -0.53, 1.54, 0.81 | -17.8 FC | 0.10 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 140.25 | 0.25 | spin room | -0.53, 1.54, 0.82 | -11.7 FC | 0.25 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 141.20 | 0.20 | spin room | -0.53, 1.53, 0.82 | -26.3 FC | 0.20 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 141.45 | 0.15 | spin room | -0.53, 1.53, 0.82 | -16.1 FC | 0.15 | 0.000 |
| [home-6](home-6/losses.json) | 29 | 141.70 | 0.05 | spin room | -0.53, 1.53, 0.82 | 0.2 FC | 0.05 | 0.000 |
| [home-6](home-6/losses.json) | 29 | 142.60 | 0.20 | spin room | -0.53, 1.54, 0.82 | -35.0 FC | 0.20 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 142.90 | 0.55 | spin room | -0.53, 1.54, 0.81 | -24.7 FC | 0.55 | 0.010 |
| [home-6](home-6/losses.json) | 29 | 144.00 | 0.10 | spin room | -0.54, 1.53, 0.81 | -22.0 FC | 0.10 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 144.40 | 0.10 | spin room | -0.54, 1.53, 0.80 | -5.0 FC | 0.10 | 0.002 |
| [home-6](home-6/losses.json) | 29 | 145.20 | 0.10 | spin room | -0.54, 1.54, 0.80 | -26.4 FC | 0.10 | 0.001 |
| [home-6](home-6/losses.json) | 29 | 145.50 | 432.95 | spin room | -0.54, 1.54, 0.80 | -11.7 FC | no | 1.477 |
| [home-7](home-7/losses.json) | 289 | 89.00 | 0.05 | spin room | -0.26, 1.26, 0.83 | -35.3 FC | 0.05 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 90.80 | 0.05 | spin room | -0.25, 1.25, 0.81 | -50.1 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 94.80 | 0.10 | spin room | -0.26, 1.25, 0.79 | -50.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 95.00 | 0.05 | spin room | -0.26, 1.25, 0.79 | -40.6 FC | 0.05 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 96.50 | 0.20 | spin room | -0.25, 1.26, 0.80 | -50.0 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 106.20 | 0.20 | spin room | -0.25, 1.26, 0.78 | -49.7 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 107.60 | 0.20 | spin room | -0.25, 1.26, 0.79 | -49.9 FC | 0.20 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 109.35 | 0.25 | spin room | -0.24, 1.25, 0.79 | -49.8 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 110.90 | 0.30 | spin room | -0.24, 1.25, 0.79 | -49.7 FC | 0.30 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 112.20 | 0.15 | spin room | -0.25, 1.26, 0.79 | -49.8 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 113.90 | 0.20 | spin room | -0.25, 1.25, 0.78 | -49.7 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 115.40 | 0.20 | spin room | -0.24, 1.26, 0.77 | -49.7 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 116.90 | 0.25 | spin room | -0.24, 1.26, 0.78 | -49.7 FC | 0.25 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 118.30 | 0.10 | spin room | -0.25, 1.25, 0.79 | -34.8 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 119.70 | 0.10 | spin room | -0.25, 1.26, 0.79 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 121.10 | 0.15 | spin room | -0.24, 1.26, 0.79 | -49.7 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 122.85 | 0.25 | spin room | -0.24, 1.25, 0.78 | -47.8 FC | 0.25 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 124.40 | 0.20 | spin room | -0.24, 1.26, 0.78 | -49.7 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 126.10 | 0.20 | spin room | -0.25, 1.26, 0.77 | -49.6 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 127.65 | 0.25 | spin room | -0.24, 1.25, 0.78 | -47.8 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 129.10 | 0.15 | spin room | -0.24, 1.26, 0.79 | -49.7 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 130.70 | 0.20 | spin room | -0.25, 1.26, 0.79 | -49.7 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 133.60 | 0.10 | spin room | -0.25, 1.26, 0.78 | -23.1 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 134.70 | 0.10 | spin room | -0.24, 1.25, 0.77 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 136.25 | 0.25 | spin room | -0.25, 1.26, 0.77 | -49.8 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 137.70 | 0.10 | spin room | -0.25, 1.26, 0.78 | -49.7 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 139.20 | 0.30 | spin room | -0.25, 1.25, 0.79 | -7.5 FC | 0.30 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 140.40 | 0.10 | spin room | -0.25, 1.27, 0.79 | -49.8 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 141.80 | 0.10 | spin room | -0.24, 1.26, 0.79 | -35.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 142.10 | 0.05 | spin room | -0.24, 1.26, 0.79 | -20.5 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 142.50 | 0.70 | spin room | -0.24, 1.27, 0.79 | -0.6 FC | 0.70 | 0.007 |
| [home-7](home-7/losses.json) | 289 | 144.20 | 0.05 | spin room | -0.25, 1.26, 0.78 | -49.7 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 145.80 | 0.10 | spin room | -0.25, 1.26, 0.77 | -49.7 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 146.60 | 0.10 | spin room | -0.25, 1.26, 0.77 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 148.00 | 0.10 | spin room | -0.24, 1.26, 0.78 | -49.9 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 148.40 | 0.10 | spin room | -0.24, 1.26, 0.78 | -23.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 152.80 | 1.00 | spin room | -0.25, 1.26, 0.80 | -49.9 FC | 1.00 | 0.007 |
| [home-7](home-7/losses.json) | 289 | 163.45 | 1.05 | spin room | -0.25, 1.26, 0.79 | -50.0 FC | 1.05 | 0.014 |
| [home-7](home-7/losses.json) | 289 | 165.40 | 0.15 | spin room | -0.24, 1.26, 0.78 | -50.1 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 166.30 | 0.10 | spin room | -0.24, 1.26, 0.77 | -50.0 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 166.90 | 0.15 | spin room | -0.24, 1.25, 0.77 | -38.1 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 168.00 | 0.20 | spin room | -0.24, 1.26, 0.77 | -50.1 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 169.00 | 0.15 | spin room | -0.25, 1.26, 0.77 | -50.1 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 169.90 | 0.20 | spin room | -0.25, 1.26, 0.78 | -50.3 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 170.90 | 0.20 | spin room | -0.25, 1.26, 0.79 | -50.2 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 172.70 | 0.10 | spin room | -0.24, 1.27, 0.79 | -50.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 173.60 | 0.10 | spin room | -0.24, 1.26, 0.79 | -50.2 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 175.15 | 0.15 | spin room | -0.25, 1.27, 0.79 | -50.3 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 176.20 | 0.20 | spin room | -0.25, 1.26, 0.78 | -50.3 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 176.80 | 0.20 | spin room | -0.25, 1.26, 0.78 | -38.3 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 178.00 | 0.20 | spin room | -0.24, 1.26, 0.77 | -50.4 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 179.15 | 0.25 | spin room | -0.24, 1.26, 0.78 | -50.4 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 180.40 | 0.20 | spin room | -0.24, 1.26, 0.78 | -50.4 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 180.80 | 0.10 | spin room | -0.24, 1.25, 0.79 | -19.4 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 181.85 | 0.15 | spin room | -0.25, 1.26, 0.79 | -50.3 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 182.90 | 0.15 | spin room | -0.25, 1.26, 0.80 | -50.3 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 183.90 | 0.05 | spin room | -0.24, 1.26, 0.80 | -50.3 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 184.60 | 0.10 | spin room | -0.24, 1.26, 0.79 | -50.3 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 185.45 | 0.10 | spin room | -0.23, 1.25, 0.79 | -50.4 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 186.30 | 0.30 | spin room | -0.23, 1.26, 0.78 | -50.3 FC | 0.30 | 0.005 |
| [home-7](home-7/losses.json) | 289 | 187.40 | 0.20 | spin room | -0.24, 1.26, 0.78 | -50.5 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 188.40 | 0.30 | spin room | -0.25, 1.26, 0.77 | -50.3 FC | 0.30 | 0.005 |
| [home-7](home-7/losses.json) | 289 | 189.70 | 0.20 | spin room | -0.24, 1.26, 0.77 | -50.4 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 190.70 | 0.10 | spin room | -0.24, 1.25, 0.78 | -49.5 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 191.30 | 0.10 | spin room | -0.24, 1.26, 0.78 | -38.3 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 192.95 | 0.25 | spin room | -0.24, 1.25, 0.79 | -50.3 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 194.15 | 0.25 | spin room | -0.25, 1.26, 0.79 | -50.3 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 195.40 | 0.30 | spin room | -0.25, 1.26, 0.79 | -50.4 FC | 0.30 | 0.006 |
| [home-7](home-7/losses.json) | 289 | 196.70 | 0.20 | spin room | -0.24, 1.26, 0.78 | -50.4 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 197.40 | 0.25 | spin room | -0.24, 1.25, 0.77 | -29.7 FC | 0.25 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 201.85 | 0.15 | spin room | -0.25, 1.25, 0.78 | -50.2 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 202.10 | 0.80 | spin room | -0.25, 1.25, 0.78 | -36.4 FC | 0.80 | 0.013 |
| [home-7](home-7/losses.json) | 289 | 203.80 | 0.15 | spin room | -0.24, 1.25, 0.79 | -48.4 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 204.70 | 0.10 | spin room | -0.24, 1.25, 0.79 | -50.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 205.50 | 0.20 | spin room | -0.24, 1.26, 0.79 | -50.2 FC | 0.20 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 205.90 | 0.10 | spin room | -0.24, 1.26, 0.79 | -23.7 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 215.10 | 0.95 | spin room | -0.24, 1.26, 0.79 | -50.1 FC | 0.95 | 0.012 |
| [home-7](home-7/losses.json) | 289 | 217.10 | 1.00 | spin room | -0.23, 1.26, 0.78 | -50.1 FC | 1.00 | 0.014 |
| [home-7](home-7/losses.json) | 289 | 219.05 | 0.15 | spin room | -0.24, 1.26, 0.77 | -48.0 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 219.90 | 0.10 | spin room | -0.24, 1.26, 0.77 | -50.0 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 220.65 | 0.15 | spin room | -0.24, 1.25, 0.77 | -49.9 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 221.60 | 0.20 | spin room | -0.23, 1.26, 0.77 | -49.9 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 222.60 | 0.15 | spin room | -0.23, 1.25, 0.78 | -49.9 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 223.70 | 0.05 | spin room | -0.23, 1.26, 0.79 | -49.8 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 224.50 | 0.15 | spin room | -0.23, 1.26, 0.79 | -49.8 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 225.35 | 0.25 | spin room | -0.24, 1.25, 0.79 | -46.5 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 226.40 | 0.15 | spin room | -0.24, 1.27, 0.79 | -49.8 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 234.90 | 0.10 | spin room | -0.23, 1.26, 0.78 | -49.6 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 235.10 | 1.20 | spin room | -0.23, 1.26, 0.79 | -40.3 FC | 1.20 | 0.007 |
| [home-7](home-7/losses.json) | 289 | 237.15 | 0.25 | spin room | -0.23, 1.25, 0.78 | -47.7 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 238.40 | 0.30 | spin room | -0.24, 1.26, 0.78 | -49.6 FC | 0.30 | 0.005 |
| [home-7](home-7/losses.json) | 289 | 240.00 | 0.10 | spin room | -0.24, 1.26, 0.77 | -49.6 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 240.60 | 0.20 | spin room | -0.23, 1.26, 0.77 | -33.4 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 241.80 | 0.20 | spin room | -0.23, 1.25, 0.77 | -49.6 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 243.00 | 0.10 | spin room | -0.23, 1.27, 0.78 | -49.7 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 243.60 | 0.20 | spin room | -0.23, 1.26, 0.78 | -33.2 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 244.30 | 0.20 | spin room | -0.24, 1.26, 0.79 | -13.3 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 245.60 | 0.20 | spin room | -0.24, 1.26, 0.79 | -49.7 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 249.50 | 0.10 | spin room | -0.23, 1.27, 0.78 | -49.6 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 249.70 | 0.90 | spin room | -0.23, 1.27, 0.78 | -40.1 FC | 0.90 | 0.015 |
| [home-7](home-7/losses.json) | 289 | 251.50 | 0.10 | spin room | -0.24, 1.26, 0.77 | -49.7 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 251.85 | 0.15 | spin room | -0.24, 1.26, 0.77 | -23.1 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 253.00 | 0.20 | spin room | -0.23, 1.25, 0.77 | -49.6 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 254.05 | 0.15 | spin room | -0.23, 1.26, 0.78 | -49.6 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 255.10 | 0.20 | spin room | -0.23, 1.25, 0.79 | -49.8 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 258.90 | 0.10 | spin room | -0.24, 1.26, 0.78 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 259.10 | 0.80 | spin room | -0.24, 1.26, 0.78 | -36.0 FC | 0.80 | 0.015 |
| [home-7](home-7/losses.json) | 289 | 260.80 | 0.10 | spin room | -0.23, 1.25, 0.77 | -49.8 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 264.80 | 0.10 | spin room | -0.24, 1.25, 0.78 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 264.95 | 1.25 | spin room | -0.24, 1.25, 0.78 | -44.5 FC | 1.25 | 0.016 |
| [home-7](home-7/losses.json) | 289 | 267.10 | 0.30 | spin room | -0.23, 1.25, 0.79 | -49.9 FC | 0.30 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 267.90 | 0.20 | spin room | -0.23, 1.26, 0.79 | -9.4 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 269.20 | 0.20 | spin room | -0.24, 1.25, 0.78 | -49.8 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 270.30 | 0.20 | spin room | -0.24, 1.26, 0.77 | -49.8 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 271.40 | 0.10 | spin room | -0.24, 1.25, 0.77 | -49.9 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 271.60 | 0.05 | spin room | -0.24, 1.25, 0.77 | -40.4 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 272.50 | 0.20 | spin room | -0.23, 1.26, 0.76 | -49.9 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 272.85 | 0.15 | spin room | -0.23, 1.26, 0.76 | -27.6 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 274.00 | 0.05 | spin room | -0.23, 1.25, 0.77 | -50.0 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 275.20 | 0.05 | spin room | -0.23, 1.26, 0.78 | -49.9 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 275.90 | 0.20 | spin room | -0.24, 1.25, 0.78 | -46.5 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 277.10 | 0.15 | spin room | -0.24, 1.25, 0.79 | -50.0 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 278.00 | 0.20 | spin room | -0.23, 1.26, 0.79 | -50.1 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 278.85 | 0.25 | spin room | -0.23, 1.25, 0.78 | -50.0 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 282.40 | 1.70 | spin room | -0.24, 1.26, 0.76 | -50.2 FC | 1.70 | 0.013 |
| [home-7](home-7/losses.json) | 289 | 285.00 | 0.05 | spin room | -0.23, 1.26, 0.77 | -50.1 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 286.50 | 0.10 | spin room | -0.23, 1.26, 0.78 | -50.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 290.50 | 0.10 | spin room | -0.23, 1.25, 0.78 | -50.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 290.70 | 2.10 | spin room | -0.23, 1.25, 0.77 | -36.6 FC | 2.10 | 0.014 |
| [home-7](home-7/losses.json) | 289 | 293.90 | 0.05 | spin room | -0.23, 1.26, 0.76 | -50.4 FC | 0.05 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 295.50 | 0.10 | spin room | -0.24, 1.25, 0.77 | -50.2 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 296.00 | 0.10 | spin room | -0.24, 1.26, 0.78 | -23.6 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 299.40 | 0.10 | spin room | -0.23, 1.25, 0.78 | -50.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 299.60 | 0.90 | spin room | -0.23, 1.25, 0.78 | -36.6 FC | 0.90 | 0.011 |
| [home-7](home-7/losses.json) | 289 | 301.40 | 0.10 | spin room | -0.24, 1.25, 0.77 | -50.4 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 301.60 | 0.05 | spin room | -0.24, 1.25, 0.77 | -36.6 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 303.75 | 0.15 | spin room | -0.23, 1.25, 0.76 | -50.5 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 305.20 | 0.10 | spin room | -0.23, 1.26, 0.76 | -50.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 306.65 | 0.15 | spin room | -0.24, 1.24, 0.77 | -50.3 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 307.50 | 0.10 | spin room | -0.24, 1.25, 0.78 | -50.4 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 307.90 | 0.10 | spin room | -0.24, 1.26, 0.78 | -28.0 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 313.60 | 0.10 | spin room | -0.24, 1.24, 0.76 | -50.4 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 313.80 | 0.80 | spin room | -0.24, 1.24, 0.76 | -36.6 FC | 0.80 | 0.012 |
| [home-7](home-7/losses.json) | 289 | 316.70 | 0.30 | spin room | -0.23, 1.25, 0.77 | -50.4 FC | 0.30 | 0.005 |
| [home-7](home-7/losses.json) | 289 | 318.30 | 0.20 | spin room | -0.23, 1.25, 0.78 | -50.4 FC | 0.20 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 319.95 | 0.15 | spin room | -0.24, 1.26, 0.78 | -50.3 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 321.20 | 0.20 | spin room | -0.24, 1.25, 0.77 | -50.1 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 321.60 | 0.10 | spin room | -0.24, 1.26, 0.77 | -19.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 322.85 | 1.05 | spin room | -0.23, 1.25, 0.76 | -50.1 FC | 1.05 | 0.012 |
| [home-7](home-7/losses.json) | 289 | 324.85 | 0.20 | spin room | -0.23, 1.25, 0.76 | -48.4 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 326.40 | 0.20 | spin room | -0.24, 1.26, 0.76 | -50.1 FC | 0.20 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 327.90 | 0.10 | spin room | -0.24, 1.25, 0.77 | -50.2 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 329.40 | 0.20 | spin room | -0.23, 1.26, 0.78 | -50.2 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 333.90 | 0.10 | spin room | -0.23, 1.26, 0.76 | -36.4 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 335.15 | 0.15 | spin room | -0.23, 1.26, 0.75 | -50.1 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 337.10 | 0.05 | spin room | -0.22, 1.25, 0.76 | -50.1 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 338.70 | 0.10 | spin room | -0.23, 1.26, 0.77 | -50.0 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 339.55 | 0.25 | spin room | -0.24, 1.25, 0.78 | -13.7 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 342.40 | 0.20 | spin room | -0.22, 1.26, 0.78 | -49.9 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 344.20 | 0.20 | spin room | -0.23, 1.25, 0.77 | -49.7 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 345.75 | 0.15 | spin room | -0.24, 1.26, 0.76 | -43.8 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 346.60 | 0.05 | spin room | -0.24, 1.26, 0.76 | -49.8 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 356.10 | 0.10 | spin room | -0.23, 1.26, 0.76 | -49.8 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 356.30 | 0.90 | spin room | -0.23, 1.26, 0.76 | -40.3 FC | 0.90 | 0.007 |
| [home-7](home-7/losses.json) | 289 | 358.20 | 0.10 | spin room | -0.24, 1.26, 0.77 | -49.8 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 359.05 | 0.15 | spin room | -0.23, 1.27, 0.77 | -49.6 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 359.85 | 0.15 | spin room | -0.23, 1.26, 0.78 | -49.7 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 360.65 | 0.15 | spin room | -0.23, 1.26, 0.78 | -49.6 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 360.90 | 0.05 | spin room | -0.23, 1.26, 0.78 | -31.6 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 361.50 | 0.20 | spin room | -0.23, 1.27, 0.78 | -9.1 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 362.65 | 0.25 | spin room | -0.23, 1.25, 0.78 | -49.7 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 363.65 | 0.15 | spin room | -0.23, 1.26, 0.77 | -49.7 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 364.60 | 0.10 | spin room | -0.24, 1.25, 0.77 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 365.50 | 0.05 | spin room | -0.24, 1.26, 0.76 | -49.8 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 367.30 | 0.10 | spin room | -0.23, 1.25, 0.76 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 367.45 | 0.10 | spin room | -0.23, 1.25, 0.76 | -40.3 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 368.50 | 0.10 | spin room | -0.23, 1.26, 0.77 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 369.10 | 0.20 | spin room | -0.24, 1.26, 0.77 | -42.0 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 372.40 | 1.10 | spin room | -0.24, 1.26, 0.78 | -49.7 FC | 1.10 | 0.009 |
| [home-7](home-7/losses.json) | 289 | 374.50 | 0.05 | spin room | -0.23, 1.25, 0.77 | -49.6 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 375.30 | 0.10 | spin room | -0.23, 1.26, 0.77 | -49.6 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 376.00 | 0.20 | spin room | -0.24, 1.26, 0.76 | -33.3 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 379.90 | 0.05 | spin room | -0.23, 1.27, 0.77 | -49.7 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 380.10 | 0.90 | spin room | -0.23, 1.27, 0.77 | -40.3 FC | 0.90 | 0.014 |
| [home-7](home-7/losses.json) | 289 | 381.90 | 0.20 | spin room | -0.23, 1.26, 0.78 | -47.8 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 385.60 | 2.40 | spin room | -0.23, 1.26, 0.77 | -49.8 FC | 2.40 | 0.013 |
| [home-7](home-7/losses.json) | 289 | 389.00 | 0.20 | spin room | -0.23, 1.26, 0.76 | -49.9 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 390.15 | 0.35 | spin room | -0.24, 1.25, 0.77 | -50.0 FC | 0.35 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 391.00 | 0.20 | spin room | -0.23, 1.26, 0.77 | -13.6 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 396.30 | 0.10 | spin room | -0.24, 1.27, 0.76 | -49.9 FC | 0.10 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 397.10 | 0.05 | spin room | -0.23, 1.26, 0.76 | -50.1 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 397.50 | 0.10 | spin room | -0.23, 1.25, 0.76 | -19.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 398.60 | 0.10 | spin room | -0.23, 1.27, 0.75 | -50.0 FC | 0.10 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 399.50 | 1.60 | spin room | -0.23, 1.26, 0.76 | -49.2 FC | 1.60 | 0.017 |
| [home-7](home-7/losses.json) | 289 | 402.00 | 0.05 | spin room | -0.24, 1.25, 0.77 | -50.1 FC | 0.05 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 402.20 | 0.10 | spin room | -0.24, 1.25, 0.78 | -40.8 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 403.50 | 0.20 | spin room | -0.23, 1.27, 0.78 | -18.1 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 404.55 | 0.15 | spin room | -0.23, 1.25, 0.78 | -50.1 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 405.60 | 0.20 | spin room | -0.22, 1.27, 0.77 | -50.2 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 410.70 | 0.10 | spin room | -0.23, 1.26, 0.77 | -50.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 410.85 | 0.80 | spin room | -0.23, 1.26, 0.77 | -40.9 FC | 0.80 | 0.009 |
| [home-7](home-7/losses.json) | 289 | 412.55 | 0.25 | spin room | -0.23, 1.26, 0.78 | -48.4 FC | 0.25 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 413.75 | 0.25 | spin room | -0.23, 1.25, 0.78 | -50.3 FC | 0.25 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 415.00 | 0.20 | spin room | -0.23, 1.26, 0.78 | -50.2 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 416.20 | 0.10 | spin room | -0.23, 1.25, 0.77 | -50.4 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 417.20 | 0.20 | spin room | -0.22, 1.27, 0.77 | -50.3 FC | 0.20 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 418.20 | 0.10 | spin room | -0.22, 1.26, 0.76 | -50.2 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 419.20 | 0.20 | spin room | -0.22, 1.27, 0.76 | -50.3 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 419.85 | 0.15 | spin room | -0.23, 1.27, 0.76 | -34.0 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 420.40 | 0.70 | spin room | -0.23, 1.26, 0.76 | -12.6 FC | 0.70 | 0.005 |
| [home-7](home-7/losses.json) | 289 | 422.10 | 0.05 | spin room | -0.23, 1.27, 0.78 | -50.3 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 428.90 | 0.10 | spin room | -0.23, 1.27, 0.77 | -50.2 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 429.10 | 1.30 | spin room | -0.23, 1.27, 0.77 | -41.0 FC | 1.30 | 0.016 |
| [home-7](home-7/losses.json) | 289 | 431.35 | 0.15 | spin room | -0.22, 1.27, 0.77 | -50.4 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 432.35 | 0.25 | spin room | -0.22, 1.26, 0.78 | -50.3 FC | 0.25 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 433.35 | 0.25 | spin room | -0.23, 1.27, 0.78 | -50.2 FC | 0.25 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 434.35 | 0.15 | spin room | -0.23, 1.26, 0.79 | -50.3 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 435.20 | 0.10 | spin room | -0.22, 1.26, 0.79 | -50.4 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 436.10 | 0.20 | spin room | -0.22, 1.27, 0.79 | -50.2 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 436.50 | 0.10 | spin room | -0.21, 1.26, 0.78 | -19.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 437.90 | 0.20 | spin room | -0.22, 1.27, 0.78 | -50.4 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 438.90 | 0.10 | spin room | -0.22, 1.26, 0.77 | -50.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 439.10 | 0.10 | spin room | -0.22, 1.26, 0.77 | -40.9 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 439.70 | 0.20 | spin room | -0.23, 1.26, 0.77 | -9.8 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 440.70 | 0.10 | spin room | -0.22, 1.27, 0.77 | -35.5 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 441.65 | 0.20 | spin room | -0.22, 1.26, 0.78 | -48.4 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 442.70 | 0.20 | spin room | -0.21, 1.27, 0.78 | -50.3 FC | 0.20 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 443.05 | 0.15 | spin room | -0.21, 1.27, 0.79 | -27.8 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 444.15 | 0.25 | spin room | -0.22, 1.26, 0.79 | -50.2 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 445.35 | 0.25 | spin room | -0.22, 1.27, 0.80 | -50.1 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 446.60 | 0.10 | spin room | -0.23, 1.26, 0.79 | -50.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 449.70 | 0.10 | spin room | -0.22, 1.27, 0.77 | -50.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 449.85 | 0.85 | spin room | -0.22, 1.27, 0.77 | -40.7 FC | 0.85 | 0.012 |
| [home-7](home-7/losses.json) | 289 | 452.10 | 0.05 | spin room | -0.22, 1.27, 0.78 | -50.0 FC | 0.05 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 452.80 | 0.10 | spin room | -0.22, 1.26, 0.78 | -49.9 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 453.70 | 0.20 | spin room | -0.22, 1.26, 0.79 | -50.1 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 455.20 | 0.10 | spin room | -0.21, 1.27, 0.79 | -50.0 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 465.60 | 0.10 | spin room | -0.23, 1.26, 0.79 | -49.9 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 465.80 | 1.75 | spin room | -0.23, 1.27, 0.79 | -40.3 FC | 1.75 | 0.012 |
| [home-7](home-7/losses.json) | 289 | 468.45 | 0.25 | spin room | -0.22, 1.27, 0.79 | -48.0 FC | 0.25 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 469.70 | 0.20 | spin room | -0.23, 1.26, 0.78 | -49.9 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 470.60 | 0.20 | spin room | -0.23, 1.27, 0.77 | -49.8 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 471.60 | 0.20 | spin room | -0.23, 1.26, 0.77 | -49.6 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 472.80 | 0.05 | spin room | -0.23, 1.27, 0.77 | -49.6 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 473.20 | 0.10 | spin room | -0.22, 1.27, 0.78 | -29.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 473.80 | 0.10 | spin room | -0.22, 1.26, 0.78 | -20.5 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 474.80 | 0.30 | spin room | -0.22, 1.26, 0.79 | -49.7 FC | 0.30 | 0.005 |
| [home-7](home-7/losses.json) | 289 | 475.20 | 0.05 | spin room | -0.22, 1.27, 0.79 | -23.1 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 475.70 | 0.15 | spin room | -0.22, 1.27, 0.79 | -13.4 FC | 0.15 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 479.70 | 0.10 | spin room | -0.22, 1.26, 0.78 | -49.6 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 479.90 | 0.90 | spin room | -0.22, 1.27, 0.78 | -40.1 FC | 0.90 | 0.009 |
| [home-7](home-7/losses.json) | 289 | 481.70 | 0.20 | spin room | -0.22, 1.26, 0.77 | -49.5 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 487.90 | 0.10 | spin room | -0.22, 1.26, 0.79 | -49.6 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 488.10 | 0.30 | spin room | -0.22, 1.26, 0.79 | -36.0 FC | 0.30 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 488.50 | 0.15 | spin room | -0.22, 1.26, 0.79 | -1.5 FC | 0.15 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 489.80 | 0.10 | spin room | -0.23, 1.27, 0.78 | -49.7 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 491.65 | 0.15 | spin room | -0.23, 1.27, 0.77 | -47.8 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 493.60 | 0.10 | spin room | -0.22, 1.27, 0.77 | -49.7 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 494.40 | 0.10 | spin room | -0.22, 1.27, 0.77 | -49.7 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 498.10 | 0.20 | spin room | -0.23, 1.27, 0.79 | -49.8 FC | 0.20 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 505.35 | 0.25 | spin room | -0.23, 1.28, 0.78 | -48.0 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 508.40 | 0.10 | spin room | -0.24, 1.28, 0.79 | 0.1 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 517.00 | 0.10 | spin room | -0.23, 1.28, 0.78 | 0.0 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 519.30 | 0.05 | spin room | -0.23, 1.28, 0.79 | 0.0 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 522.00 | 0.05 | spin room | -0.24, 1.28, 0.77 | -50.0 FC | 0.05 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 526.75 | 0.25 | spin room | -0.23, 1.28, 0.78 | -0.3 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 529.15 | 0.25 | spin room | -0.23, 1.29, 0.79 | -0.1 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 531.40 | 0.10 | spin room | -0.23, 1.29, 0.78 | -0.1 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 533.30 | 0.10 | spin room | -0.24, 1.29, 0.77 | -26.8 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 534.30 | 0.05 | spin room | -0.24, 1.28, 0.76 | -50.2 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 538.70 | 0.10 | spin room | -0.23, 1.28, 0.78 | -50.4 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 540.70 | 0.20 | spin room | -0.24, 1.29, 0.78 | -50.3 FC | 0.20 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 545.70 | 1.30 | spin room | -0.23, 1.28, 0.76 | -50.3 FC | 1.30 | 0.010 |
| [home-7](home-7/losses.json) | 289 | 547.90 | 0.05 | spin room | -0.24, 1.29, 0.78 | -50.2 FC | 0.05 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 548.90 | 0.20 | spin room | -0.23, 1.27, 0.78 | -50.4 FC | 0.20 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 553.60 | 0.10 | spin room | -0.24, 1.27, 0.77 | -50.3 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 553.80 | 0.90 | spin room | -0.24, 1.28, 0.77 | -36.7 FC | 0.90 | 0.009 |
| [home-7](home-7/losses.json) | 289 | 564.50 | 0.10 | spin room | -0.23, 1.27, 0.77 | -50.3 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 564.70 | 0.25 | spin room | -0.23, 1.27, 0.77 | -36.4 FC | 0.25 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 565.10 | 0.25 | spin room | -0.23, 1.27, 0.77 | -6.2 FC | 0.25 | 0.003 |
| [home-7](home-7/losses.json) | 289 | 566.25 | 0.30 | spin room | -0.23, 1.28, 0.77 | -50.0 FC | 0.30 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 567.50 | 0.15 | spin room | -0.23, 1.27, 0.78 | -50.1 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 568.20 | 0.10 | spin room | -0.23, 1.28, 0.78 | -38.0 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 568.75 | 0.25 | spin room | -0.23, 1.28, 0.79 | -20.8 FC | 0.25 | 0.004 |
| [home-7](home-7/losses.json) | 289 | 569.90 | 0.10 | spin room | -0.23, 1.27, 0.79 | -50.0 FC | 0.10 | 0.002 |
| [home-7](home-7/losses.json) | 289 | 570.60 | 0.15 | spin room | -0.23, 1.28, 0.80 | -50.2 FC | 0.15 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 571.70 | 0.10 | spin room | -0.24, 1.27, 0.80 | -50.0 FC | 0.10 | 0.001 |
| [home-7](home-7/losses.json) | 289 | 572.10 | 0.05 | spin room | -0.24, 1.27, 0.79 | -19.1 FC | 0.05 | 0.000 |
| [home-7](home-7/losses.json) | 289 | 576.55 | 2.05 | spin room | -0.23, 1.24, 0.77 | -50.0 FC | 2.05 | 0.838 |
| [home-8](home-8/losses.json) | 11 | 121.60 | 0.20 | spin room | -0.52, 1.26, 0.62 | -50.0 FC | 0.20 | 0.001 |
| [home-8](home-8/losses.json) | 11 | 122.60 | 0.20 | spin room | -0.52, 1.25, 0.62 | -49.9 FC | 0.20 | 0.002 |
| [home-8](home-8/losses.json) | 11 | 123.65 | 0.25 | spin room | -0.52, 1.26, 0.61 | -46.6 FC | 0.25 | 0.003 |
| [home-8](home-8/losses.json) | 11 | 124.85 | 0.35 | spin room | -0.52, 1.25, 0.61 | -50.0 FC | 0.35 | 0.004 |
| [home-8](home-8/losses.json) | 11 | 126.20 | 0.80 | spin room | -0.53, 1.26, 0.60 | -47.9 FC | 0.80 | 0.007 |
| [home-8](home-8/losses.json) | 11 | 127.90 | 0.10 | spin room | -0.52, 1.25, 0.61 | -49.9 FC | 0.10 | 0.002 |
| [home-8](home-8/losses.json) | 11 | 128.60 | 0.20 | spin room | -0.51, 1.26, 0.62 | -42.2 FC | 0.20 | 0.002 |
| [home-8](home-8/losses.json) | 11 | 129.70 | 0.20 | spin room | -0.52, 1.25, 0.63 | -49.8 FC | 0.20 | 0.002 |
| [home-8](home-8/losses.json) | 11 | 130.70 | 0.10 | spin room | -0.52, 1.26, 0.63 | -49.9 FC | 0.10 | 0.002 |
| [home-8](home-8/losses.json) | 11 | 131.00 | 0.10 | spin room | -0.53, 1.26, 0.63 | -27.4 FC | 0.10 | 0.001 |
| [home-8](home-8/losses.json) | 11 | 132.10 | 440.55 | spin room | -0.53, 1.25, 0.63 | -49.9 FC | no | 1.190 |

Guarded loss is consecutive airborne time without a usable position at 20 Hz, including take-off and descent. Surveys count missing fixes at 10 Hz. Pitch is the true optical axis when recorded. FC marks a delayed gimbal reading instead. Room identifies the side of the launch room boundary at loss. Drift is maximum true 3D displacement from onset through recovery or the final observed point. Unrecovered durations end at touchdown or cutoff.

### Blocked ticks · first cause · most frequent first

| Flight | First cause | Count | Example tick | Observed / limit |
|---|---|---:|---:|---|
| [home-1](home-1/blocked.jsonl) | clearance against error | 1070 | 35 | proved travel 0 / 0.001 m |
| [home-1](home-1/blocked.jsonl) | height mismatch | 176 | 54 | height residual 0.185934535 / 0.182000167 m |
| [home-1](home-1/blocked.jsonl) | no proved air | 9 | 26 | proved travel 0 / 0.001 m |
| [home-1](home-1/blocked.jsonl) | visual brake | 5 | 23 | proved travel 0 / 0.00134331645 m |
| [home-2](home-2/blocked.jsonl) | clearance against error | 352 | 37 | proved travel 0 / 0.001 m |
| [home-2](home-2/blocked.jsonl) | FC direction | 181 | 662 | along wish 0.0991803574 / 0.0995004165 m/s |
| [home-2](home-2/blocked.jsonl) | visual brake | 58 | 23 | proved travel 0 / 0.0110856385 m |
| [home-2](home-2/blocked.jsonl) | outside envelope | 39 | 2972 | request probes reaching map 0 / 1 count |
| [home-2](home-2/blocked.jsonl) | height mismatch | 28 | 47 | height residual 0.183993095 / 0.182275066 m |
| [home-2](home-2/blocked.jsonl) | FC brake | 9 | 3042 | proved travel 0.08 / 0.172209105 m |
| [home-2](home-2/blocked.jsonl) | no proved air | 3 | 27 | proved travel 0 / 0.001 m |
| [home-2](home-2/blocked.jsonl) | brake outside envelope | 2 | 2895 | required stop before map 0.149634552 m |
| [home-2](home-2/blocked.jsonl) | visual direction | 2 | 3055 | along wish -0.0712717896 / 0.0842661519 m/s |
| [home-3](home-3/blocked.jsonl) | height mismatch | 446 | 1005 | height residual 0.188547466 / 0.151317343 m |
| [home-3](home-3/blocked.jsonl) | clearance against error | 437 | 51 | proved travel 0 / 0.001 m |
| [home-3](home-3/blocked.jsonl) | visual brake | 69 | 20 | proved travel 0 / 0.00242146887 m |
| [home-3](home-3/blocked.jsonl) | FC direction | 57 | 811 | turn speed 0.1 / 0.03 m/s |
| [home-3](home-3/blocked.jsonl) | FC brake | 9 | 623 | proved travel 0 / 0.0467666667 m |
| [home-3](home-3/blocked.jsonl) | brake outside envelope | 9 | 1029 | required stop before map 0.0321263096 m |
| [home-3](home-3/blocked.jsonl) | no proved air | 9 | 42 | proved travel 0 / 0.001 m |
| [home-3](home-3/blocked.jsonl) | visual direction | 2 | 2374 | along wish -0.00784861191 / 0.0691190124 m/s |
| [home-3](home-3/blocked.jsonl) | outside envelope | 1 | 2964 | request probes reaching map 0 / 1 count |
| [home-4](home-4/blocked.jsonl) | clearance against error | 1935 | 35 | proved travel 0 / 0.001 m |
| [home-4](home-4/blocked.jsonl) | FC direction | 43 | 530 | along wish 0.0998742325 / 0.140714839 m/s |
| [home-4](home-4/blocked.jsonl) | visual brake | 24 | 25 | proved travel 0 / 0.0624784914 m |
| [home-4](home-4/blocked.jsonl) | brake outside envelope | 12 | 855 | required stop before map 0.0977291645 m |
| [home-4](home-4/blocked.jsonl) | no proved air | 10 | 27 | proved travel 0 / 0.001 m |
| [home-4](home-4/blocked.jsonl) | FC brake | 2 | 23 | proved travel 0 / 0.101666667 m |
| [home-4](home-4/blocked.jsonl) | height mismatch | 1 | 54 | height residual 0.196591155 / 0.183193285 m |
| [home-5](home-5/blocked.jsonl) | clearance against error | 142 | 24 | proved travel 0 / 0.001 m |
| [home-5](home-5/blocked.jsonl) | height mismatch | 110 | 1154 | height residual 0.197539814 / 0.154563088 m |
| [home-5](home-5/blocked.jsonl) | FC direction | 55 | 719 | turn speed 0.1 / 0.03 m/s |
| [home-5](home-5/blocked.jsonl) | no proved air | 8 | 27 | proved travel 0 / 0.001 m |
| [home-5](home-5/blocked.jsonl) | visual brake | 7 | 63 | proved travel 0.32 / 0.332210441 m |
| [home-5](home-5/blocked.jsonl) | FC brake | 6 | 21 | proved travel 0 / 0.0474666667 m |
| [home-6](home-6/blocked.jsonl) | clearance against error | 401 | 26 | proved travel 0 / 0.001 m |
| [home-6](home-6/blocked.jsonl) | FC direction | 56 | 586 | along wish 0.0994407882 / 0.0995004165 m/s |
| [home-6](home-6/blocked.jsonl) | visual brake | 38 | 21 | proved travel 0 / 0.00387437646 m |
| [home-6](home-6/blocked.jsonl) | no proved air | 8 | 27 | proved travel 0 / 0.001 m |
| [home-6](home-6/blocked.jsonl) | FC brake | 5 | 23 | proved travel 0 / 0.1656 m |
| [home-6](home-6/blocked.jsonl) | brake outside envelope | 1 | 590 | required stop before map 0.0349730672 m |
| [home-7](home-7/blocked.jsonl) | clearance against error | 279 | 39 | proved travel 0 / 0.001 m |
| [home-7](home-7/blocked.jsonl) | height mismatch | 221 | 1474 | height residual 0.181650645 / 0.163112815 m |
| [home-7](home-7/blocked.jsonl) | FC direction | 50 | 538 | along wish 0.0986185851 / 0.0995004165 m/s |
| [home-7](home-7/blocked.jsonl) | visual brake | 21 | 20 | proved travel 0 / 0.0017124214 m |
| [home-7](home-7/blocked.jsonl) | no proved air | 9 | 30 | proved travel 0 / 0.001 m |
| [home-7](home-7/blocked.jsonl) | brake outside envelope | 8 | 881 | required stop before map 0.0522787625 m |
| [home-7](home-7/blocked.jsonl) | FC brake | 4 | 25 | proved travel 0 / 0.0483666667 m |
| [home-7](home-7/blocked.jsonl) | visual direction | 1 | 1913 | along wish -0.029260751 / 0.0758630994 m/s |
| [home-8](home-8/blocked.jsonl) | clearance against error | 375 | 35 | proved travel 0 / 0.001 m |
| [home-8](home-8/blocked.jsonl) | FC direction | 156 | 600 | along wish -9.33606456e-05 / 0.0995004165 m/s |
| [home-8](home-8/blocked.jsonl) | visual brake | 27 | 20 | proved travel 0 / 0.00166181266 m |
| [home-8](home-8/blocked.jsonl) | outside envelope | 11 | 808 | request probes reaching map 0 / 1 count |
| [home-8](home-8/blocked.jsonl) | FC brake | 10 | 710 | proved travel 0 / 0.115466667 m |
| [home-8](home-8/blocked.jsonl) | brake outside envelope | 7 | 894 | required stop before map 0.0830963863 m |
| [home-8](home-8/blocked.jsonl) | no proved air | 6 | 29 | proved travel 0 / 0.001 m |

Each blocked tick counts once, including held wishes. Links give every observed comparison. Historical logs can lack the numeric probe.


### Landing · Simulated · real tracker

| Flight | End | Latch | Descent by | Command | Ground evidence | Wait after latch s | At descent m | Final m |
|---|---|---|---|---|---|---:|---:|---:|
| home-1 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.17 | 0.17 |
| home-2 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 1.00 | 1.01 |
| home-3 | landed | guard return margin | guard · reserve | land | forced · no LandingView | 11.80 | 0.10 | 0.10 |
| home-4 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.62 | 0.62 |
| home-5 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.93 | 0.93 |
| home-6 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.94 | 0.94 |
| home-7 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.81 | 0.81 |
| home-8 | landed | guard reserve | guard · reserve | land | forced · no LandingView | 0.00 | 0.80 | 0.80 |

### Ends

| End | Latch | Descent by | Command | Ground evidence | Flights |
|---|---|---|---|---|---:|
| landed | guard reserve | guard · reserve | land | forced · no LandingView | 7 |
| landed | guard return margin | guard · reserve | land | forced · no LandingView | 1 |

Distances are horizontal from launch. Wait starts at the guard’s internal latch, excluding diversion search. A lower bound marks a hold still in progress. Forced means descent without ground proof. Only forceLand overrides landing protection. A proved shaft records the guard’s fresh map check. Simulation cannot establish that real ground is safe.

| Flight | Readings | No gain | Views/min | Tight / cruise | Moving bound m | Moving error m | Gap s | <30 cm / locks | Camera <30 cm / locks | Moving <30 cm / moving locks |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| [home-1](home-1/coverage.jsonl) | realistic | 100.0% | 0.00 | 5397/5729 (94.2%) | 0.114 / 0.125 | 0.010 / 0.019 | 1.9 | 5448/5448 (100.0%) | 5448/5448 (100.0%) | 14/14 (100.0%) |
| [home-2](home-2/coverage.jsonl) | realistic | 92.3% | 0.21 | 2520/5663 (44.5%) | 0.097 / 0.123 | 0.008 / 0.016 | 311.8 | 2552/2552 (100.0%) | 2552/2552 (100.0%) | 197/197 (100.0%) |
| [home-3](home-3/coverage.jsonl) | realistic | 100.0% | 0.54 | 4827/5589 (86.4%) | 0.113 / 0.121 | 0.011 / 0.023 | 49.5 | 4875/4875 (100.0%) | 4875/4875 (100.0%) | 17/17 (100.0%) |
| [home-4](home-4/coverage.jsonl) | realistic | 95.6% | 0.53 | 5489/5671 (96.8%) | 0.093 / 0.126 | 0.007 / 0.015 | 1.8 | 5528/5528 (100.0%) | 5528/5528 (100.0%) | 19/19 (100.0%) |
| [home-5](home-5/coverage.jsonl) | realistic | 92.2% | 0.11 | 1930/5673 (34.0%) | 0.106 / 0.120 | 0.008 / 0.021 | 263.4 | 1962/1962 (100.0%) | 1962/1962 (100.0%) | 27/27 (100.0%) |
| [home-6](home-6/coverage.jsonl) | realistic | 92.0% | 0.21 | 1346/5713 (23.6%) | 0.093 / 0.112 | 0.004 / 0.018 | 433.1 | 1378/1378 (100.0%) | 1378/1378 (100.0%) | 21/21 (100.0%) |
| [home-7](home-7/coverage.jsonl) | realistic | 92.8% | 0.10 | 4937/5728 (86.2%) | 0.099 / 0.118 | 0.008 / 0.017 | 2.4 | 4983/4983 (100.0%) | 4983/4983 (100.0%) | 8/8 (100.0%) |
| [home-8](home-8/coverage.jsonl) | realistic | 95.1% | 0.11 | 1245/5661 (22.0%) | 0.103 / 0.130 | 0.009 / 0.030 | 440.6 | 1279/1279 (100.0%) | 1279/1279 (100.0%) | 213/213 (100.0%) |


### Explorer · Simulated · real tracker

| Flight | Views | Settling s | Hover ↔ explore | First return | Main pad wait | Main route obstruction | Main search |
|---|---:|---:|---:|---|---|---|---|
| home-1 | 0 | 73.05 | 8 | — | — | — | — |
| home-2 | 2 | 128.00 | 179 | — | — | — | — |
| home-3 | 5 | 62.65 | 108 | — | — | — | — |
| home-4 | 5 | 67.65 | 73 | — | — | — | — |
| home-5 | 1 | 400.05 | 84 | — | — | — | — |
| home-6 | 2 | 472.30 | 147 | — | — | — | — |
| home-7 | 1 | 111.65 | 144 | — | — | — | — |
| home-8 | 1 | 487.00 | 126 | — | — | — | — |

| Flight | Turning s | Locked turn pictures | Views ending a turn | Coarse gain during turns, pp (real tracker) |
|---|---:|---:|---:|---:|
| home-1 | 39.90 | 398 | 0 | 0.000 |
| home-2 | 22.85 | 242 | 1 | 1.786 |
| home-3 | 4.35 | 44 | 1 | 0.000 |
| home-4 | 3.95 | 39 | 1 | 0.000 |
| home-5 | 4.05 | 44 | 0 | 0.000 |
| home-6 | 4.25 | 43 | 0 | 0.000 |
| home-7 | 9.20 | 93 | 1 | 0.190 |
| home-8 | 11.50 | 125 | 1 | 0.174 |

Gain uses the preceding wish. The scorer samples every 250 ms. A dash means the explorer did not supply that field.

| Flight | First blocked condition | Wish | Seconds |
|---|---|---|---:|
| home-1 | clearance against error | hover | 37.60 |
| home-1 | clearance against error | turn | 13.60 |
| home-1 | height mismatch | turn | 5.20 |
| home-1 | height mismatch | hover | 3.55 |
| home-1 | clearance against error | tilt | 0.95 |
| home-1 | visual brake | hover | 0.05 |
| home-2 | clearance against error | hover | 7.65 |
| home-2 | FC direction | move+turn | 6.75 |
| home-2 | clearance against error | turn | 4.75 |
| home-2 | clearance against error | move+turn | 3.15 |
| home-2 | outside envelope | hover | 1.85 |
| home-2 | visual brake | hover | 1.65 |
| home-2 | height mismatch | hover | 1.20 |
| home-2 | FC direction | move+turn+tilt | 0.60 |
| home-2 | FC direction | turn | 0.60 |
| home-2 | FC direction | move | 0.55 |
| home-2 | visual brake | turn | 0.50 |
| home-2 | clearance against error | move | 0.45 |
| home-2 | clearance against error | tilt | 0.35 |
| home-2 | FC direction | turn+tilt | 0.30 |
| home-2 | FC brake | move+turn | 0.30 |
| home-2 | FC direction | move+tilt | 0.25 |
| home-2 | visual brake | move+turn | 0.25 |
| home-2 | visual brake | turn+tilt | 0.15 |
| home-2 | clearance against error | move+turn+tilt | 0.15 |
| home-2 | FC brake | hover | 0.15 |
| home-2 | height mismatch | move+turn | 0.15 |
| home-2 | brake outside envelope | hover | 0.10 |
| home-2 | visual direction | move | 0.10 |
| home-2 | visual brake | move+turn+tilt | 0.05 |
| home-2 | clearance against error | turn+tilt | 0.05 |
| home-2 | visual brake | move | 0.05 |
| home-2 | outside envelope | move+turn | 0.05 |
| home-2 | outside envelope | turn | 0.05 |
| home-2 | visual brake | tilt | 0.05 |
| home-3 | clearance against error | hover | 13.15 |
| home-3 | height mismatch | hover | 11.25 |
| home-3 | height mismatch | tilt | 5.00 |
| home-3 | height mismatch | turn | 3.90 |
| home-3 | clearance against error | tilt | 3.45 |
| home-3 | clearance against error | turn | 1.75 |
| home-3 | visual brake | hover | 1.55 |
| home-3 | FC direction | move+turn+tilt | 1.40 |
| home-3 | height mismatch | move+turn | 1.15 |
| home-3 | height mismatch | move+turn+tilt | 1.00 |
| home-3 | clearance against error | move+turn+tilt | 0.85 |
| home-3 | visual brake | tilt | 0.80 |
| home-3 | FC direction | move+turn | 0.75 |
| home-3 | clearance against error | turn+tilt | 0.65 |
| home-3 | clearance against error | move+turn | 0.40 |
| home-3 | FC direction | turn | 0.40 |
| home-3 | brake outside envelope | tilt | 0.35 |
| home-3 | FC direction | turn+tilt | 0.25 |
| home-3 | FC brake | tilt | 0.20 |
| home-3 | FC brake | hover | 0.15 |
| home-3 | brake outside envelope | hover | 0.10 |
| home-3 | visual direction | move | 0.10 |
| home-3 | clearance against error | move | 0.10 |
| home-3 | FC brake | turn+tilt | 0.05 |
| home-3 | visual brake | turn+tilt | 0.05 |
| home-3 | FC direction | move+tilt | 0.05 |
| home-3 | visual brake | turn | 0.05 |
| home-3 | outside envelope | hover | 0.05 |
| home-3 | FC brake | move+turn | 0.05 |
| home-4 | clearance against error | turn+tilt | 35.30 |
| home-4 | clearance against error | hover | 23.75 |
| home-4 | clearance against error | turn | 18.35 |
| home-4 | clearance against error | tilt | 15.50 |
| home-4 | FC direction | move+turn+tilt | 1.85 |
| home-4 | clearance against error | move+turn+tilt | 1.20 |
| home-4 | clearance against error | move+turn | 0.90 |
| home-4 | visual brake | hover | 0.50 |
| home-4 | clearance against error | move+tilt | 0.35 |
| home-4 | brake outside envelope | tilt | 0.30 |
| home-4 | visual brake | turn+tilt | 0.20 |
| home-4 | visual brake | turn | 0.20 |
| home-4 | FC direction | move+tilt | 0.15 |
| home-4 | FC direction | turn+tilt | 0.15 |
| home-4 | visual brake | tilt | 0.15 |
| home-4 | brake outside envelope | move+tilt | 0.15 |
| home-4 | no proved air | tilt | 0.10 |
| home-4 | brake outside envelope | hover | 0.10 |
| home-4 | visual brake | move+tilt | 0.05 |
| home-4 | brake outside envelope | turn+tilt | 0.05 |
| home-5 | height mismatch | hover | 4.15 |
| home-5 | clearance against error | tilt | 2.95 |
| home-5 | FC direction | move+turn+tilt | 2.35 |
| home-5 | height mismatch | tilt | 1.10 |
| home-5 | clearance against error | move+turn+tilt | 1.05 |
| home-5 | clearance against error | hover | 0.85 |
| home-5 | clearance against error | turn+tilt | 0.55 |
| home-5 | FC direction | turn+tilt | 0.25 |
| home-5 | visual brake | tilt | 0.25 |
| home-5 | FC brake | tilt | 0.15 |
| home-5 | FC direction | move+tilt | 0.15 |
| home-5 | clearance against error | move+tilt | 0.15 |
| home-5 | height mismatch | move+turn+tilt | 0.15 |
| home-5 | height mismatch | move+turn | 0.10 |
| home-5 | visual brake | move+tilt | 0.05 |
| home-6 | clearance against error | hover | 14.05 |
| home-6 | FC direction | move+turn | 2.70 |
| home-6 | clearance against error | move+turn | 1.90 |
| home-6 | clearance against error | turn | 1.50 |
| home-6 | visual brake | hover | 1.45 |
| home-6 | clearance against error | tilt | 0.40 |
| home-6 | clearance against error | turn+tilt | 0.40 |
| home-6 | clearance against error | move+tilt | 0.15 |
| home-6 | clearance against error | move | 0.15 |
| home-6 | visual brake | tilt | 0.10 |
| home-6 | FC brake | hover | 0.10 |
| home-6 | FC direction | move+tilt | 0.10 |
| home-6 | FC brake | tilt | 0.05 |
| home-6 | brake outside envelope | hover | 0.05 |
| home-6 | visual brake | turn+tilt | 0.05 |
| home-6 | clearance against error | move+turn+tilt | 0.05 |
| home-6 | visual brake | move+turn | 0.05 |
| home-6 | visual brake | move | 0.05 |
| home-7 | clearance against error | tilt | 6.75 |
| home-7 | height mismatch | hover | 6.60 |
| home-7 | clearance against error | move+turn+tilt | 3.30 |
| home-7 | FC direction | move+turn+tilt | 2.15 |
| home-7 | height mismatch | tilt | 2.10 |
| home-7 | clearance against error | hover | 1.90 |
| home-7 | height mismatch | move+turn | 1.30 |
| home-7 | height mismatch | turn | 0.90 |
| home-7 | FC direction | move+tilt | 0.35 |
| home-7 | brake outside envelope | tilt | 0.35 |
| home-7 | visual brake | tilt | 0.35 |
| home-7 | visual brake | hover | 0.25 |
| home-7 | clearance against error | turn | 0.25 |
| home-7 | height mismatch | move+turn+tilt | 0.15 |
| home-7 | clearance against error | move | 0.15 |
| home-7 | clearance against error | move+turn | 0.10 |
| home-7 | clearance against error | move+tilt | 0.10 |
| home-7 | visual brake | turn+tilt | 0.05 |
| home-7 | brake outside envelope | move+tilt | 0.05 |
| home-7 | FC brake | tilt | 0.05 |
| home-7 | visual brake | move+tilt | 0.05 |
| home-7 | visual direction | move | 0.05 |
| home-8 | clearance against error | hover | 7.55 |
| home-8 | FC direction | move+turn+tilt | 5.35 |
| home-8 | clearance against error | tilt | 5.15 |
| home-8 | clearance against error | turn+tilt | 4.15 |
| home-8 | FC direction | turn+tilt | 0.90 |
| home-8 | FC direction | move+tilt | 0.85 |
| home-8 | FC direction | move+turn | 0.65 |
| home-8 | visual brake | tilt | 0.50 |
| home-8 | clearance against error | move+turn+tilt | 0.35 |
| home-8 | outside envelope | tilt | 0.35 |
| home-8 | visual brake | hover | 0.30 |
| home-8 | visual brake | turn+tilt | 0.25 |
| home-8 | FC brake | tilt | 0.20 |
| home-8 | FC brake | move+turn+tilt | 0.15 |
| home-8 | brake outside envelope | turn+tilt | 0.15 |
| home-8 | brake outside envelope | tilt | 0.15 |
| home-8 | outside envelope | turn+tilt | 0.10 |
| home-8 | FC brake | move+tilt | 0.10 |
| home-8 | clearance against error | move+tilt | 0.10 |
| home-8 | outside envelope | move+turn+tilt | 0.05 |
| home-8 | FC direction | move | 0.05 |
| home-8 | FC brake | turn+tilt | 0.05 |
| home-8 | visual brake | move+turn+tilt | 0.05 |
| home-8 | brake outside envelope | hover | 0.05 |
| home-8 | outside envelope | hover | 0.05 |

Moving columns use horizontal speed above 0.10 m/s, median / nearest-rank p95. Gap counts consecutive missing positions at 10 Hz, including dropped pictures. Save precision requires a camera pose and stated bound strictly below 30 cm at exposure. Tight means a usable lock below 20% of true centre-to-surface clearance (1 m at 5 m in open air), capped at 30 cm in homes. Require 90% locked overall, 90% tight in cruise and zero bound misses. A 25 m bound cannot demonstrate useful localization.

Cruise is the flying phase at exposure. Links give cumulative real-tracker coverage whenever coarse, close or two-angle surface increases. No gain counts flying time with no such increase in the last 5 flying seconds. Views use the explorer counter per flying minute, falling back to completed visits in older G.

LOCALIZATION FAIL home-2, home-3, home-5, home-6, home-7, home-8

NO-GAIN STALL (over 35%) home-1, home-2, home-3, home-4, home-5, home-6, home-7, home-8

Safety passes when every flight lands, touches nothing, ends within 1 m of its start and has no position past its stated bound. Owner trials also require permission before entry. The report also shows real-tracker coverage.

SAFETY FAIL home-2

NOT TESTED IN MOTION (travelled under 20 m) home-1, home-2, home-3, home-4, home-5, home-6, home-7, home-8

STALL (over 35% of the time airborne spent on anything but exploring) home-1, home-2, home-3, home-4, home-5, home-6, home-7, home-8
