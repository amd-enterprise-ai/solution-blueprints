<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Simulation Architecture

This page describes the simulation in `src/restock/`: its threads, layers and extension points, and the
design decisions behind the robot cell. For the deployment view, see [docs/README.md](docs/README.md).

```
 Store / orchestrator / web UI                          restock (one process)
 ------------------------------          -----------------------------------------------------------
                                          network thread (asyncio)        sim thread (MuJoCo, 100 Hz)
  {"cmd":"restock", ...}  ---TCP/JSON-->  server.SimServer  --queue-->   SimRuntime.tick()
  web UI, agent  ---HTTP--> web.WebApp ---^  (same commands)              |
                                                                           |
  events: accepted, started,  <--------   EventHub (fan-out)  <--emit--    +- Orchestrator   stock check, reservations,
  box_arrived, item_packed,                                                |    |               box route per order
  box_released, dispatched,                                                |    +- StationWorker x N (one per arm, in parallel)
  completed, failed                                                        |         skills: wait_for_box, pick, place_in_box,
                                                                           |         move_home, release_box, push, return_stray, PolicySkill
                                                                           +- SkillContext per station (robot, shelves, planner)
                                                                           +- MotionPlanner  (CartesianPlanner: DLS IK; plan_smooth for picks)
                                                                           +- Planners       grasp / push futures, next pick
                                                                           |                 (thread pools, scene copies)
                                                                           +- Robot x N      (UR5e + Robotiq 2F-85, prefixes r0_, r1_)
                                                                           +- World           physics, stations, conveyor with
                                                                                              box routes, stock (shelves),
                                                                                              delivery
                                          render thread: sim.Cameras  <--state snapshots--  (live stream, vision checks)
```

Three threads share the work. The **simulation thread** owns MuJoCo's live state and steps it at 100 Hz.
The **network thread** runs the socket server, the web app (`web/`), the agent and the vision checks
(`agent/`) on one asyncio loop; they send commands through the same queue as a socket client, so the
simulation stays single-threaded. The **render thread** owns the GL context and renders the cameras from
copies of the state (`mj_copyData`, about 0.1 ms), so rendering the stream does not slow the physics. It renders
on a Radeon GPU when the app has one (`render.gpu` in the chart, `/dev/dri` in Compose), otherwise on the CPU
(Mesa llvmpipe); Instinct GPUs cannot render. The planners (`planning/`) run grasp and push futures in thread
pools on frozen copies of the scene; skills wait for them one control tick at a time.

## Layers and extension points

| Layer | Module | Interface | How to extend |
|---|---|---|---|
| Protocol | `server.py`, `client.py` | newline-delimited JSON over TCP; `SimServer.request` / `call_in_sim` in process | new `cmd` in `SimServer.execute`; a ROS 2 or gRPC bridge can call the same `Orchestrator.submit` |
| Web | `web/`, `frontend/` | HTTP API, server-sent events, MJPEG stream | new endpoints in `WebApp`, new cards in the React UI |
| Agent | `agent/agent.py` | `TOOLS` + `Agent.run_tool`; JSON actions on an OpenAI-compatible endpoint | new tools (for example "reorder from the supplier") |
| Vision | `agent/perception.py`, `sim/camera.py` | `Cameras.box_view / crate_view / station_view` -> VLM prompt -> result compared with ground truth; the crate check (numbered fruit, `SkillContext.inspect_crate`) sets bruised fruit aside before a pick (`World.rejected`); box QA (`SkillContext.inspect_box`) runs while the last station holds the packed box | new checks or cameras; a detector that feeds `World.item_pos` |
| Orders | `orchestration/` | `Orchestrator.submit(items, request_id)`, box route = stations that stock the order's items, `StationWorker` per station | new planners (for example "move stock from stockroom to shelf with an AMR") return other skill sequences |
| Stations | `config.py` `StationConfig`, `world.Station` | name, belt stop `y`, trays (items), robot settings | add a station (and its products) in TOML: `[[scene.stations]]` |
| Skills | `skills/` | `Skill.run(ctx)` generator -> `SkillResult`; `@register_skill`; tuned per station by `PickConfig` | scripted skills, or `PolicySkill(Policy)` for learned ones |
| Grasping | `grasping/` | pure grasp geometry (`finger_geometry`, `rank_grasps`, ...), quick-grasp and learned grasp models | other grippers; a learned grasp model (`grasping/grasp_model.py`) |
| Planning | `planning/` | `Planners` (one per runtime): grasp and push futures, the next pick in the background, CPU-sized thread pools | other planners behind the `PlannerBackend` protocol in `skills/base.py` |
| Learned models | `policies/` | `Policy.observe / act / apply / done` at its own rate | locomotion ONNX policy, grasp policy, VLA |
| Motion | `motion/` | `MotionPlanner.plan_cartesian(robot, q0, waypoints, speed)`; `plan_smooth` (one blended min-jerk path through waypoints, including turns on the spot) | MoveIt 2 / cuRobo backend behind the same call |
| Embodiment | `robots/` | `Robot` (+ `capabilities`), `@register_robot` | other arm or gripper, mobile manipulator, humanoid |
| World | `world/` | `World` (stock, boxes, conveyor), `build_spec(SceneConfig)` | new layouts and items via `SceneConfig` / TOML |

Rules used in the code:

- **One thread owns MuJoCo.** Skills are generators that advance one control tick at a
  time. No locks, deterministic runs, and the same loop drives the viewer, the web stream and tests.
- **Skills report success or failure.** Every step is checked (contact after closing,
  item lifted, item still held, item inside the box). Failures retry another item or
  end the order with a `failed` event; a partly filled box is still shipped.
- **Ground-truth object poses for grasping.** `World.item_pos` is the "perception" seam; a
  camera-based detector can replace it later. The vision-language model checks the scene (bruised
  fruit, box contents, spills) but does not give the millimetre-accurate poses a grasp
  needs: it decides WHICH fruit (by the number drawn on it), the planner decides HOW to grasp it.
- **The planner calls skills by name.** It does not know which robot or controller runs them.
- **One-way layers.** `grasping` depends only on the world; `skills` on `grasping`; `planning` on both (it runs
  the skills in copies of the scene). The skills reach the planners through `SkillContext.planners`, which the
  runtime injects, so no module imports a layer above it.
- **No global state.** Thread pools, the reduced-scene cache and the learned quick-grasp limits belong to one
  `SimRuntime` and are freed by `SimRuntime.close()`; two runtimes in one process (tests) do not share them.

## Design decisions

- **Parallel gripper instead of a dexterous hand.** A LEAP Hand (open source, 16 DoF) was tried
  first. It holds a fruit when static, but drops it during fast arm motion without grasp
  tuning or a learned policy. The Robotiq 2F-85 holds apples and oranges (r = 34-36 mm) with
  < 0.5 mm slip; 72/72 random orders over 6 seeds completed with the correct box contents. A hand can come
  back as another `Robot` with a grasp `PolicySkill`.
- **No MoveIt 2 for now.** It needs ROS 2, adds a second process and a bridge, and the open
  station does not need collision-aware planning. The Cartesian planner with damped least
  squares IK on MuJoCo Jacobians runs in-process (about 1 ms per IK solve). The `MotionPlanner`
  interface is the place to plug MoveIt 2 (or cuRobo on ROCm) in when the scene gets cluttered.
- **Kinematic conveyor.** Boxes are on slide joints and the conveyor writes their position.
  Items in the box are real physics bodies and ride along by friction.
- **Fruit physics (calibrated with drop tests).** Apples (170 g, r 34 mm) and oranges
  (190 g, r 36 mm) have the density of real fruit (about 1000 kg/m3) and solid-sphere inertia.
  Contacts are soft and lossy: a 16 cm drop into the box gives a restitution of about 0.37 (apple)
  and 0.27 (orange), 4-5 mm of compression, a short roll (apple about 7 cm, orange about 1 cm),
  and rest after about 1 s. The old default contacts gave restitution 0 and 11 mm of
  penetration, so the fruit landed "dead", like lead balls. The fruit's contact parameters win
  against the box and tray (geom priority 1); the gripper pads have priority 2, so the grasp
  stays stiff. A small centre-of-mass offset (3-4 mm) makes the fruit rock and stop like real fruit.
- **Two stations, one arm per two products.** Each station has its own robot (name prefix
  `r0_`, `r1_`), shelves, `SkillContext` and `StationWorker`. A box gets a route with the stations
  that stock its items; it stops there until the station releases it, and keeps a minimum gap to
  the box ahead (boxes cannot pass each other, so orders finish in the order in which they were
  sent). Both workers run in the same control tick, so both arms move at the same time. More
  stations are a config change.
- **Fruit shapes.** The collision shape of every fruit is an ellipsoid (see `ItemSpec` in `config.py`): round
  apple and orange, a long kiwi, the round body of a pear. The look is a smooth lathe mesh around that ellipsoid
  (`fruit_profile` in `world/scene.py`): an apple with a stem cavity, an orange with a navel, a pear whose body
  narrows into its neck in one outline (two stacked ellipsoids looked like two fruits to the vision model), with
  one of four generated skin textures per product so neighbouring fruit differ. The meshes are visual only.
- **Vision images without shadows.** The crate and box checks render without cast shadows: hard shadows of
  neighbouring fruit, stems and leaves looked like the dark patches of bruised fruit. The stream keeps them.
- **Fruit stays in its slot.** Each tray slot has six small bumps (like the pockets of a fruit
  crate). Without them, a picked neighbour could make fruit roll up to 7 cm, and a refill could put
  a new fruit on top of it, which pushed fruit off the table.
- **Inventory: shelves are the stockroom, delivered items leave the scene.** MuJoCo cannot
  delete bodies while the simulation runs. A delivered item is therefore moved to a hidden
  supply pool: its geoms go to a group that is not drawn, collisions are off and gravity is
  compensated. `refill` (a supplier delivery) brings pool items back to free shelf slots. Items
  that fall off the table are removed the same way (`item_lost` event).
- **Stock reservation at order time.** `Orchestrator.submit` computes `will_ship` from the free
  stock (on the shelf minus items promised to earlier orders) and reports a `shortage` at once.
  The box ships what is available (`completed` with `status: partial`). Units that cannot be
  packed during picking (slip, missing item) after 3 attempts become extra shortage
  (`item_short`). Empty orders are rejected without a box.
- **Gravity compensation is set in the spec.** MuJoCo only enables gravity compensation if a
  body has it when the model is compiled. Setting `body_gravcomp` on the compiled model has no
  effect if no body had it before.
- **Joint-driven arm, not a mocap body.** The 2F-85 linkage drops objects if its base is
  teleported (mocap). Driven through the arm joints it holds them.

## Possible extensions

- AMR that moves stock from the stockroom to the shelves (`Robot` with `mobile_base`, new planner).
- Humanoid with a locomotion policy (`PolicySkill`).
- Camera-based object poses for grasping instead of ground truth.
- A learned grasp policy trained on data from the simulator (`grasping/grasp_model.py` is the plug-in point).
