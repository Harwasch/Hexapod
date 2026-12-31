# Simulate on iPhone

Keep the right button out of the place until the phone can show the robot moving in that scan. The [manifest route](../api/app/api/v1/sim.py) supplies [collision geometry](../api/app/schemas/sim.py) in metres, Z up. It has no robot rig, controls or time-stamped robot poses. The web app adds the [robot](../web/src/scene/simulator/physics/robots.ts) and runs [MuJoCo in a worker](../web/src/scene/simulator/physics/sim.worker.ts). The phone's Metal and SceneKit viewers draw the scan. Neither provides that simulation.

1. Run the same robot and solver on a service. Return a versioned rig, the transform to the displayed scan, and time-stamped link and object poses. Support start, pause, drive and reset. Keep commands isolated from physical robots.
2. Match the scene and scan revision, convert axes and quaternion order using the [web convention](../web/src/scene/simulator/physics/frame.ts), and render the rig with depth against the room. Hide the action for missing assets, offline sessions, `404 sim_pending` and stale `X-Sim-Pending: 1` responses.
3. Test registration, contact, command handling and dropped frames in a made-up room. Check cost and heat on a phone. Once those pass, show Simulate to the right of Scan, close other panels on entry and keep **Simulated** visible.
